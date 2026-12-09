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
import math
import time
import socket
import struct
import threading
import logging
from typing import Any, Dict, Optional, Tuple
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

# Standard GigE Vision 2.0 bootstrap timestamp tick frequency registers (64-bit Hz)
# Note: 0x0938 is GevHeartbeatTimeout; 0x093C/0x0940 are GevTimestampTickFrequencyHigh/Low.
REG_GEV_TIMESTAMP_TICK_FREQ_HIGH = 0x093C
REG_GEV_TIMESTAMP_TICK_FREQ_LOW = 0x0940

# Standard Baumer registers (verified from Baumer_VCXG-32C.xml)
REG_ACQ_START_STOP = 0x82000004      # 0 = Start, 1 = Stop
REG_ACQ_MODE = 0x82000038            # 0 = Continuous, 1 = SingleFrame
REG_ACQ_FRAME_RATE = 0x82000028      # BigEndian 32-bit: bit31=Enable, bits30..0=period_us (1e6/fps)
REG_ACQ_FRAME_RATE_MIN = 0x6000002C  # RO: max period_us -> min_fps = 1e6/val
FRAME_RATE_ENABLE_BIT = 0x80000000
FRAME_RATE_PERIOD_MASK = 0x7FFFFFFF
REG_PAYLOAD_SIZE = 0x88010100        # 3145728 bytes (2048x1536 Bayer8)
REG_PIXEL_FORMAT = 0x8200002C        # 0x01080009 (BayerRG8)
REG_EXPOSURE_TIME = 0x82000008       # In microseconds (us)
REG_BALANCE_WHITE_AUTO = 0x88000100  # 0 = Off, 1 = Once, 2 = Continuous
REG_GAIN_RED = 0x82028004            # 4.12 fixed-point (gain * 4096, min 1.0)
REG_GAIN_GREEN_RED = 0x82028008
REG_GAIN_GREEN_BLUE = 0x8202800C
REG_GAIN_BLUE = 0x82028010
GAIN_FIXED_SCALE = 4096              # 2**12 per Baumer_VCXG-32C.xml convGain
FALLBACK_LINUX_PACKET_DELAY = 15000  # Used only if hardware FPS cap cannot be written


def ip_to_uint32(ip_str: str) -> int:
    return struct.unpack('>I', socket.inet_aton(ip_str))[0]


def encode_frame_rate_reg(fps: float, enable: bool = True) -> int:
    """Encode (AcquisitionFrameRateEnable, AcquisitionFrameRate) into Baumer 0x82000028."""
    clamped_fps = max(0.5, min(60.0, float(fps)))
    period_us = max(1, min(1_000_000_000, int(round(1_000_000.0 / clamped_fps))))
    return (FRAME_RATE_ENABLE_BIT if enable else 0) | (period_us & FRAME_RATE_PERIOD_MASK)


def decode_frame_rate_reg(reg_val: int) -> Tuple[bool, float, int]:
    """Decode Baumer 0x82000028 -> (enabled, fps_hz, period_us)."""
    enabled = bool(reg_val & FRAME_RATE_ENABLE_BIT)
    period_us = int(reg_val & FRAME_RATE_PERIOD_MASK)
    fps_hz = (1_000_000.0 / period_us) if period_us > 0 else 0.0
    return enabled, fps_hz, period_us


class BaumerCamera:
    def __init__(
        self,
        camera_ip: str = "169.254.123.85",
        host_ip: str = "169.254.128.78",
        packet_size: int = 1440,
        packet_delay: Optional[int] = None,
        target_fps: float = 15.0,
        max_queue: int = 2,
    ):
        self.camera_ip = camera_ip
        self.host_ip = host_ip
        self.packet_size = int(packet_size)
        self.target_fps = max(1.0, min(60.0, float(target_fps)))
        self.max_queue = max(1, int(max_queue))
        self._explicit_packet_delay = packet_delay is not None
        # Moderate burst smoothing only (not used as the frame-rate limiter when HW FPS cap is active)
        if packet_delay is None:
            env_delay = os.environ.get("BAUMER_PACKET_DELAY")
            if env_delay and env_delay.isdigit():
                self.packet_delay = int(env_delay)
                self._explicit_packet_delay = True
            else:
                self.packet_delay = 8000 if sys.platform.startswith("linux") else 42000
        else:
            self.packet_delay = int(packet_delay)

        self.client = None
        self.receiver = None
        self.is_streaming = False
        self.width = 2048
        self.height = 1536
        self.payload_bytes = 2048 * 1536
        self.current_exposure_us = 25000  # Default 25 ms
        self.tick_frequency_hz = 1_000_000_000
        self.estimated_transfer_time_ms = 45.0
        self.frame_rate_enabled = False
        self.configured_fps: Optional[float] = None
        self.frame_rate_fallback_active = False

        # Stream health & measured camera FPS counters
        self.dropped_incomplete_frames = 0
        self.completed_frames = 0
        self._stream_started_at: Optional[float] = None
        self._cam_fps_sample_t: Optional[float] = None
        self._cam_fps_sample_emitted: int = 0
        self._measured_camera_fps: float = 0.0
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

            # Read GigE Vision timestamp tick frequency (Hz) & payload size for exact pacing math
            try:
                hi = self.client.read_reg(REG_GEV_TIMESTAMP_TICK_FREQ_HIGH) & 0xFFFFFFFF
                lo = self.client.read_reg(REG_GEV_TIMESTAMP_TICK_FREQ_LOW) & 0xFFFFFFFF
                freq = (hi << 32) | lo
                if 1_000_000 <= freq <= 10_000_000_000:
                    self.tick_frequency_hz = int(freq)
            except Exception as e:
                logger.debug(f"Could not read GevTimestampTickFrequency (using 1 GHz default): {e}")

            try:
                psize = int(self.client.read_reg(REG_PAYLOAD_SIZE))
                if psize > 0:
                    self.payload_bytes = psize
            except Exception:
                pass

            # Cap camera acquisition frame rate at the source BEFORE starting stream
            self._configure_source_frame_rate()
            return True

    def _configure_source_frame_rate(self) -> None:
        """
        Enable AcquisitionFrameRateEnable=True and set AcquisitionFrameRate=target_fps
        via Baumer register 0x82000028, tune moderate packet_delay so full-frame transfer
        stays well within the frame period, and log the exact timing calculation.
        Falls back cleanly to packet_delay=15000 if hardware FPS registers fail.
        """
        try:
            self.set_frame_rate(self.target_fps, enable=True)
            enabled, actual_fps, period_us = self.read_frame_rate()
            if not enabled or actual_fps <= 0.0:
                raise RuntimeError(
                    f"Frame-rate readback verification failed (enabled={enabled}, fps={actual_fps:.2f})"
                )

            self.frame_rate_enabled = True
            self.configured_fps = round(actual_fps, 2)
            self.frame_rate_fallback_active = False

            frame_period_ms = 1000.0 / actual_fps
            data_per_pkt = max(1, self.packet_size - 8)
            packets_per_frame = math.ceil(self.payload_bytes / data_per_pkt)
            # 1 Gbps wire time including Ethernet/IP/UDP/GVSP framing (~46 B overhead)
            wire_time_ms = (packets_per_frame * (self.packet_size + 46) * 8.0) / 1_000_000.0

            # Keep packet_delay as moderate burst smoothing only: target total transfer <= 70% of frame period
            if not self._explicit_packet_delay and sys.platform.startswith("linux"):
                budget_delay_ms = max(0.0, frame_period_ms * 0.70 - wire_time_ms)
                max_safe_ticks = int((budget_delay_ms / 1000.0) * self.tick_frequency_hz / max(1, packets_per_frame))
                self.packet_delay = max(1000, min(8000, max_safe_ticks))

            delay_total_ms = (packets_per_frame * self.packet_delay / float(self.tick_frequency_hz)) * 1000.0
            transfer_time_ms = wire_time_ms + delay_total_ms
            self.estimated_transfer_time_ms = transfer_time_ms
            exp_cap_fps = (1_000_000.0 / self.current_exposure_us) if self.current_exposure_us > 0 else actual_fps
            effective_est_fps = min(actual_fps, exp_cap_fps)

            logger.info(
                "Baumer source FPS capped: target=%.1f Hz, readback=%.2f Hz "
                "(0x82000028 enabled=%s, period=%d us; ResultingFrameRate not exposed by VCXG-32C XML, "
                "exposure-bounded est=%.2f Hz)",
                self.target_fps,
                actual_fps,
                enabled,
                period_us,
                effective_est_fps,
            )
            logger.info(
                "Baumer GVSP transfer budget @ %.2f FPS (period=%.1f ms): %d pkts x (%dB wire + %d ticks @ %d Hz) "
                "-> wire=%.1f ms + delay=%.1f ms = %.1f ms total (%.0f%% of frame period)",
                actual_fps,
                frame_period_ms,
                packets_per_frame,
                self.packet_size,
                self.packet_delay,
                self.tick_frequency_hz,
                wire_time_ms,
                delay_total_ms,
                transfer_time_ms,
                (transfer_time_ms / frame_period_ms) * 100.0 if frame_period_ms > 0 else 0.0,
            )
        except Exception as e:
            self.frame_rate_enabled = False
            self.configured_fps = None
            self.frame_rate_fallback_active = True
            if not self._explicit_packet_delay and sys.platform.startswith("linux"):
                self.packet_delay = FALLBACK_LINUX_PACKET_DELAY
            logger.warning(
                "Could not set Baumer hardware AcquisitionFrameRate (0x82000028): %s — "
                "falling back to packet_delay=%d ticks.",
                e,
                self.packet_delay,
            )

    def set_frame_rate(self, fps: float, enable: bool = True) -> None:
        """Write AcquisitionFrameRateEnable + AcquisitionFrameRate to Baumer register 0x82000028."""
        with self._lock:
            if not self.client:
                raise RuntimeError("Camera not connected.")
            reg_val = encode_frame_rate_reg(fps, enable=enable)
            self.client.write_reg(REG_ACQ_FRAME_RATE, reg_val)

    def read_frame_rate(self) -> Tuple[bool, float, int]:
        """Read back AcquisitionFrameRateEnable + AcquisitionFrameRate from 0x82000028."""
        with self._lock:
            if not self.client:
                raise RuntimeError("Camera not connected.")
            reg_val = int(self.client.read_reg(REG_ACQ_FRAME_RATE)) & 0xFFFFFFFF
            return decode_frame_rate_reg(reg_val)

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
            # pyGigEVision's _FrameBuffer.missing_packets() treats any not-yet-arrived packet
            # as missing once age > initial_packet_timeout. Keep timeout comfortably above
            # full-frame transfer time (while well under frame_retention=400ms) so in-flight
            # tail packets never trigger spurious PACKETRESEND bursts.
            resend_grace_s = max(0.095, round((self.estimated_transfer_time_ms * 2.0) / 1000.0, 3))
            print(
                f"Configuring Stream Channel 0 -> Host IP {effective_host} "
                f"(max_queue={self.max_queue}, resend_grace={resend_grace_s*1000:.0f}ms)..."
            )
            self.receiver = gv.GVSPReceiver(
                local_ip="",
                camera_ip=self.camera_ip,
                max_queue=self.max_queue,
                packet_size=self.packet_size,
                initial_packet_timeout=resend_grace_s,
                frame_retention=0.4
            )
            try:
                self.receiver.start()

                self.dropped_incomplete_frames = 0
                self.completed_frames = 0
                now_m = time.monotonic()
                self._stream_started_at = now_m
                self._cam_fps_sample_t = now_m
                self._cam_fps_sample_emitted = 0
                self._measured_camera_fps = 0.0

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
            except Exception:
                # Always tear down receiver thread & UDP socket if stream init fails mid-way
                if self.receiver is not None:
                    try:
                        self.receiver.stop()
                    except Exception:
                        pass
                    try:
                        self.receiver.close()
                    except Exception:
                        pass
                    self.receiver = None
                self.is_streaming = False
                raise

    def get_frame(self, timeout: float = 2.0):
        """
        Retrieve next COMPLETE frame from the camera.
        Returns:
          - (bgr_image, metadata_dict) on a complete frame
          - (None, metadata_dict) when an incomplete frame (complete=False or missing_packets>0) was dropped
          - (None, None) on timeout or when not streaming
        """
        if not self.is_streaming or not self.receiver:
            return None, None

        res = self.receiver.get_frame_with_info(timeout=timeout)
        if res is None:
            return None, None

        raw_frame, info = res
        info = dict(info) if isinstance(info, dict) else {}
        missing_packets = int(info.get("missing_packets", 0) or 0)
        is_complete = info.get("complete", missing_packets == 0)

        if (is_complete is False) or (missing_packets > 0):
            self.dropped_incomplete_frames += 1
            if self.dropped_incomplete_frames == 1 or (self.dropped_incomplete_frames % 20 == 0):
                logger.warning(
                    "Dropped incomplete Baumer GVSP frame (block_id=%s, missing_packets=%d, total_dropped=%d)",
                    info.get("block_id"),
                    missing_packets,
                    self.dropped_incomplete_frames,
                )
            return None, info

        h = info.get("height", self.height)
        w = info.get("width", self.width)
        self.height, self.width = h, w

        try:
            # Reshape raw 1D array to 2D Bayer
            bayer_img = raw_frame.reshape((h, w))
            # Demosaic BayerBG8 to BGR color for correct color fidelity (Blue is Blue, Red is Red)
            bgr_img = cv2.cvtColor(bayer_img, cv2.COLOR_BayerBG2BGR)
            self.completed_frames += 1
            return bgr_img, info
        except Exception as e:
            logger.warning(f"Error processing frame: {e}")
            return None, None

    def get_stream_stats(self) -> Dict[str, Any]:
        """Return live GVSP receiver counters, incomplete-frame drop count, and measured camera FPS."""
        now_m = time.monotonic()
        st = getattr(self.receiver, "stats", None) if self.receiver is not None else None
        emitted = int(getattr(st, "frames_emitted", 0)) if st is not None else self.completed_frames + self.dropped_incomplete_frames
        complete = int(getattr(st, "frames_complete", 0)) if st is not None else self.completed_frames
        incomplete = max(
            self.dropped_incomplete_frames,
            int(getattr(st, "frames_incomplete", 0)) if st is not None else 0,
        )
        dropped_q = int(getattr(st, "frames_dropped_queue_full", 0)) if st is not None else 0
        resend_req = int(getattr(st, "resend_requested", 0)) if st is not None else 0
        resend_rec = int(getattr(st, "resend_recovered", 0)) if st is not None else 0
        resend_fail = int(getattr(st, "resend_failed", 0)) if st is not None else 0

        if self._cam_fps_sample_t is not None:
            dt = now_m - self._cam_fps_sample_t
            if dt >= 1.5:
                delta_frames = max(0, emitted - self._cam_fps_sample_emitted)
                self._measured_camera_fps = round(delta_frames / dt, 2)
                self._cam_fps_sample_t = now_m
                self._cam_fps_sample_emitted = emitted

        uptime_min = max(1.0 / 60.0, (now_m - self._stream_started_at) / 60.0) if self._stream_started_at else 1.0 / 60.0
        return {
            "configured_fps": self.configured_fps if self.configured_fps is not None else self.target_fps,
            "frame_rate_capped": self.frame_rate_enabled,
            "measured_fps": self._measured_camera_fps,
            "packet_delay_ticks": self.packet_delay,
            "max_queue": self.max_queue,
            "frames_received": emitted,
            "frames_complete": complete,
            "frames_incomplete": incomplete,
            "dropped_incomplete_frames": self.dropped_incomplete_frames,
            "incomplete_per_min": round(incomplete / uptime_min, 2),
            "frames_dropped_queue_full": dropped_q,
            "queue_drops_per_min": round(dropped_q / uptime_min, 2),
            "resend_requested": resend_req,
            "resend_recovered": resend_rec,
            "resend_failed": resend_fail,
        }

    def stop_stream(self):
        """Stop video acquisition and release stream receiver (even after partial start failure)."""
        with self._lock:
            was_streaming = self.is_streaming
            self.is_streaming = False
            if was_streaming:
                try:
                    if self.client:
                        self.client.write_reg(REG_ACQ_START_STOP, 1)
                except Exception:
                    pass

            if self.receiver is not None:
                try:
                    self.receiver.stop()
                except Exception:
                    pass
                try:
                    self.receiver.close()
                except Exception:
                    pass
                self.receiver = None
            if was_streaming:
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
