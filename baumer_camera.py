"""
Baumer VCXG.2-32C GigE Camera Driver for macOS
==============================================
Client: Milma Kottayam Dairy
Company: Goose Industrial Solutions

Handles GigE Vision 2.0 communication, control channel privilege,
stream configuration, Bayer demosaicing, and packet pacing on macOS.
"""

import os
import sys
import time
import socket
import struct
import threading
import logging
import cv2
import numpy as np
import pyGigEVision as gv
import pyGigEVision.gvsp as gvsp
from pyGigEVision.standard import (
    REG_CCP,
    REG_HEARTBEAT_TIMEOUT,
    REG_SC_HOST_PORT,
    REG_SC_PACKET_SIZE,
    REG_SC_DEST_ADDR,
    REG_SC_PACKET_DELAY,
)

logger = logging.getLogger("BaumerCamera")

# Ensure Bayer formats are registered into pyGigEVision
PFNC_BAYER_RG8 = 0x01080009
PFNC_BAYER_GB8 = 0x0108000A
PFNC_BAYER_GR8 = 0x01080008
PFNC_BAYER_BG8 = 0x0108000B

for fmt in [PFNC_BAYER_RG8, PFNC_BAYER_GB8, PFNC_BAYER_GR8, PFNC_BAYER_BG8]:
    gvsp.PIXEL_BPP[fmt] = 1
    gvsp.PIXEL_DTYPE[fmt] = np.uint8

# Standard Baumer registers (verified from Baumer_VCXG-32C.xml)
REG_ACQ_START_STOP = 0x82000004   # 0 = Start, 1 = Stop
REG_ACQ_MODE = 0x82000038         # 0 = Continuous, 1 = SingleFrame
REG_PAYLOAD_SIZE = 0x88010100     # 3145728 bytes
REG_PIXEL_FORMAT = 0x8200002C     # 0x01080009 (BayerRG8)
REG_EXPOSURE_TIME = 0x82000008    # In microseconds (us)
REG_BALANCE_WHITE_AUTO = 0x88000100  # 0 = Off, 1 = Once, 2 = Continuous
REG_GAIN_RED = 0x82028004         # 4.12 fixed-point (gain * 4096, min 1.0)
REG_GAIN_GREEN_RED = 0x82028008
REG_GAIN_GREEN_BLUE = 0x8202800C
REG_GAIN_BLUE = 0x82028010
GAIN_FIXED_SCALE = 4096           # 2**12 per Baumer_VCXG-32C.xml convGain


def ip_to_uint32(ip_str: str) -> int:
    return struct.unpack('>I', socket.inet_aton(ip_str))[0]


class BaumerCamera:
    def __init__(self, camera_ip="169.254.123.85", host_ip="169.254.128.78", packet_size=1440, packet_delay=None):
        self.camera_ip = camera_ip
        self.host_ip = host_ip
        self.packet_size = packet_size
        # Linux / Raspberry Pi 5 native Gigabit eth0 with 32MB UDP buffer handles fast 8000-tick pacing (~25-30 FPS);
        # macOS USB-C Ethernet dongles need gentler 42000-tick pacing to prevent dropped packets.
        if packet_delay is None:
            env_delay = os.environ.get("BAUMER_PACKET_DELAY")
            if env_delay and env_delay.isdigit():
                self.packet_delay = int(env_delay)
            else:
                self.packet_delay = 8000 if sys.platform.startswith("linux") else 42000
        else:
            self.packet_delay = packet_delay
        self.client = None
        self.receiver = None
        self.is_streaming = False
        self.width = 2048
        self.height = 1536
        self.current_exposure_us = 25000  # Default 25 ms
        self._lock = threading.RLock()

    def get_effective_host_ip(self) -> str:
        """Determines the local IP address through which the camera is reachable."""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((self.camera_ip, 3956))
            local_ip = s.getsockname()[0]
            s.close()
            if local_ip and not local_ip.startswith("127."):
                return local_ip
        except Exception:
            pass
        return self.host_ip or "169.254.128.78"

    def connect(self):
        """Connect to camera via GVCP and claim control privilege."""
        with self._lock:
            if self.client is not None:
                return True

            # Probe for any online GigE Vision cameras on the network
            try:
                discovered = gv.GVCPClient.discover(timeout=0.4)
                if discovered:
                    # Prefer specified IP, else first discovered camera
                    target = next((c for c in discovered if c.get("ip") == self.camera_ip), discovered[0])
                    print(f"✓ Discovered GigE camera: {target.get('model', 'Baumer')} at {target['ip']}")
                    self.camera_ip = target["ip"]
                    if target.get("interface_ip"):
                        self.host_ip = target["interface_ip"]
            except Exception as e:
                logger.debug(f"Discovery probe: {e}")

            print(f"Connecting to Baumer VCXG.2-32C at {self.camera_ip}...")
            # Use empty local_ip so the OS binds cleanly to 0.0.0.0 without Errno 49
            self.client = gv.GVCPClient(self.camera_ip, local_ip="", timeout=2.0)
            self.client.connect()
            print("✓ Connected. Acquired CCP control.")

            # Read current exposure & lock hardware AWB OFF with unity (1.0) channel gains
            # (Phase 1: all calibrated WB gains run in deterministic linear-light software LUT)
            try:
                self.current_exposure_us = self.client.read_reg(REG_EXPOSURE_TIME)
                if self.current_exposure_us < 10000:
                    self.set_exposure_time(25000)
                self.set_balance_white_auto(0)
                self.set_channel_gains(1.0, 1.0, 1.0)
                print("✓ Hardware BalanceWhiteAuto LOCKED OFF; channel gains fixed at unity (1.0).")
            except Exception as e:
                print(f"Note locking hardware WB: {e}")
            return True

    def set_balance_white_auto(self, mode: int = 0):
        """Set Baumer hardware BalanceWhiteAuto: 0=Off, 1=Once, 2=Continuous."""
        with self._lock:
            if self.client:
                mode_val = max(0, min(2, int(mode)))
                self.client.write_reg(REG_BALANCE_WHITE_AUTO, mode_val)

    def set_channel_gains(self, r_gain: float = 1.0, g_gain: float = 1.0, b_gain: float = 1.0):
        """
        Write Baumer per-channel digital gains (4.12 fixed-point, min 1.0).
        Phase 1 keeps these fixed at (1.0, 1.0, 1.0) with BalanceWhiteAuto=Off.
        """
        with self._lock:
            if self.client:
                r_raw = max(GAIN_FIXED_SCALE, int(round(max(1.0, float(r_gain)) * GAIN_FIXED_SCALE)))
                g_raw = max(GAIN_FIXED_SCALE, int(round(max(1.0, float(g_gain)) * GAIN_FIXED_SCALE)))
                b_raw = max(GAIN_FIXED_SCALE, int(round(max(1.0, float(b_gain)) * GAIN_FIXED_SCALE)))
                self.client.write_reg(REG_GAIN_RED, r_raw)
                self.client.write_reg(REG_GAIN_GREEN_RED, g_raw)
                self.client.write_reg(REG_GAIN_GREEN_BLUE, g_raw)
                self.client.write_reg(REG_GAIN_BLUE, b_raw)

    def read_channel_gains(self):
        """Read back current Baumer hardware digital gains (R, Gr, Gb, B) as floats."""
        with self._lock:
            if not self.client:
                return None
            return {
                "r": round((self.client.read_reg(REG_GAIN_RED) & 0xFFFF) / GAIN_FIXED_SCALE, 4),
                "gr": round((self.client.read_reg(REG_GAIN_GREEN_RED) & 0xFFFF) / GAIN_FIXED_SCALE, 4),
                "gb": round((self.client.read_reg(REG_GAIN_GREEN_BLUE) & 0xFFFF) / GAIN_FIXED_SCALE, 4),
                "b": round((self.client.read_reg(REG_GAIN_BLUE) & 0xFFFF) / GAIN_FIXED_SCALE, 4),
                "awb_mode": self.client.read_reg(REG_BALANCE_WHITE_AUTO) & 0x3,
            }

    def set_exposure_time(self, exposure_us: int):
        """Set exposure time in microseconds (e.g. 20000 = 20ms)."""
        with self._lock:
            if self.client:
                exposure_us = max(500, min(100000, exposure_us))
                self.client.write_reg(REG_EXPOSURE_TIME, int(exposure_us))
                self.current_exposure_us = exposure_us
                print(f"Exposure set to {exposure_us / 1000.0:.1f} ms ({exposure_us} µs)")

    def start_stream(self):
        """Configure stream channel and start continuous acquisition."""
        with self._lock:
            if not self.client:
                raise RuntimeError("Camera not connected. Call connect() first.")
            if self.is_streaming:
                return

            effective_host = self.get_effective_host_ip()
            print(f"Configuring Stream Channel 0 -> Host IP {effective_host}...")
            self.receiver = gv.GVSPReceiver(
                local_ip="",
                camera_ip=self.camera_ip,
                packet_size=self.packet_size,
                initial_packet_timeout=0.015,
                frame_retention=0.4
            )
            self.receiver.start()

            # Stream Channel 0 config
            self.client.write_reg(REG_HEARTBEAT_TIMEOUT, 3000)
            self.client.write_reg(REG_SC_DEST_ADDR, ip_to_uint32(effective_host))
            self.client.write_reg(REG_SC_HOST_PORT, self.receiver.port)
            self.client.write_reg(REG_SC_PACKET_SIZE, self.packet_size)
            self.client.write_reg(REG_SC_PACKET_DELAY, self.packet_delay)

            # Continuous Acquisition mode
            self.client.write_reg(REG_ACQ_MODE, 0)
            # Acquisition Start
            self.client.write_reg(REG_ACQ_START_STOP, 0)
            self.is_streaming = True
            print("✓ Continuous video acquisition active.")

    def get_frame(self, timeout=2.0):
        """
        Retrieve next frame from the camera.
        Returns: (bgr_image, metadata_dict) or (None, None)
        """
        if not self.is_streaming or not self.receiver:
            return None, None

        res = self.receiver.get_frame_with_info(timeout=timeout)
        if res is None:
            return None, None

        raw_frame, info = res
        h = info.get("height", self.height)
        w = info.get("width", self.width)
        self.height, self.width = h, w

        try:
            # Reshape raw 1D array to 2D Bayer
            bayer_img = raw_frame.reshape((h, w))
            # Demosaic BayerBG8 to BGR color for correct color fidelity (Blue is Blue, Red is Red)
            bgr_img = cv2.cvtColor(bayer_img, cv2.COLOR_BayerBG2BGR)
            return bgr_img, info
        except Exception as e:
            logger.warning(f"Error processing frame: {e}")
            return None, None

    def stop_stream(self):
        """Stop video acquisition and release stream receiver."""
        with self._lock:
            if not self.is_streaming:
                return
            self.is_streaming = False
            try:
                if self.client:
                    self.client.write_reg(REG_ACQ_START_STOP, 1)
            except Exception:
                pass

            if self.receiver:
                try:
                    self.receiver.stop()
                    self.receiver.close()
                except Exception:
                    pass
                self.receiver = None
            print("✓ Camera stream stopped.")

    def disconnect(self):
        """Stop stream and release camera control."""
        self.stop_stream()
        with self._lock:
            if self.client:
                try:
                    self.client.disconnect()
                except Exception:
                    pass
                self.client = None
            print("✓ Disconnected from Baumer camera.")
