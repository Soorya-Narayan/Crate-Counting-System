#!/usr/bin/env python3
"""
Compile milma_best.onnx -> milma_best.hef for Raspberry Pi AI HAT+ (Hailo-8L 13 TOPS)
=====================================================================================
Run this script inside an x86_64 Linux environment with the Hailo Dataflow Compiler
installed (Ubuntu 22.04, Windows WSL2, Hailo AI Software Suite Docker, or Google Colab).

Usage:
    python3 compile_milma_hef.py \
        --onnx ../milma_best.onnx \
        --calib-dir ../master_yolo_dataset/images/train \
        --output ../milma_best.hef
"""

import argparse
import glob
import os
import cv2
import numpy as np


def load_calibration_images(calib_dir: str, max_images: int = 64, imgsz: int = 640) -> np.ndarray:
    paths = sorted(
        glob.glob(os.path.join(calib_dir, "*.jpg"))
        + glob.glob(os.path.join(calib_dir, "*.jpeg"))
        + glob.glob(os.path.join(calib_dir, "*.png"))
    )
    if not paths:
        raise FileNotFoundError(f"No calibration images found in {calib_dir}")

    # Uniformly sample across dataset for balanced green/orange/purple crate coverage
    step = max(1, len(paths) // max_images)
    selected = paths[::step][:max_images]
    print(f"Loading {len(selected)} calibration images from {calib_dir}...")

    calib = np.zeros((len(selected), imgsz, imgsz, 3), dtype=np.float32)
    for idx, p in enumerate(selected):
        bgr = cv2.imread(p)
        if bgr is None:
            continue
        h, w = bgr.shape[:2]
        scale = min(imgsz / w, imgsz / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        resized = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        canvas = np.full((imgsz, imgsz, 3), 114, dtype=np.uint8)
        px, py = (imgsz - nw) // 2, (imgsz - nh) // 2
        canvas[py:py + nh, px:px + nw] = rgb
        calib[idx] = canvas.astype(np.float32)
    return calib


def main():
    parser = argparse.ArgumentParser(description="Compile Milma YOLOv8s ONNX to Hailo-8L HEF")
    parser.add_argument("--onnx", default="../milma_best.onnx", help="Path to milma_best.onnx")
    parser.add_argument("--calib-dir", default="../master_yolo_dataset/images/train", help="Calibration images folder")
    parser.add_argument("--alls", default="milma_yolov8s.alls", help="Hailo model script (.alls)")
    parser.add_argument("--output", default="../milma_best.hef", help="Output HEF path")
    parser.add_argument("--max-calib", type=int, default=64, help="Number of calibration images (64-128 recommended)")
    args = parser.parse_args()

    from hailo_sdk_client import ClientRunner

    model_name = "milma_yolov8s"
    runner = ClientRunner(hw_arch="hailo8l")

    print(f"[1/3] Parsing ONNX model: {args.onnx} (hw_arch=hailo8l)...")
    # YOLOv8s standard 6 head output nodes before DFL/Concat (auto-discovered if end_node_names omitted,
    # or falls back to Hailo Model Zoo YOLOv8s end nodes)
    try:
        runner.translate_onnx_model(
            args.onnx,
            model_name,
            start_node_names=["images"],
            end_node_names=[
                "/model.22/cv2.0/cv2.0.2/Conv",
                "/model.22/cv3.0/cv3.0.2/Conv",
                "/model.22/cv2.1/cv2.1.2/Conv",
                "/model.22/cv3.1/cv3.1.2/Conv",
                "/model.22/cv2.2/cv2.2.2/Conv",
                "/model.22/cv3.2/cv3.2.2/Conv",
            ],
            net_input_shapes={"images": [1, 3, 640, 640]},
        )
    except Exception as e:
        print(f"Standard YOLOv8s head node names differed ({e}); retrying with automatic ONNX parser...")
        runner.translate_onnx_model(
            args.onnx,
            model_name,
            start_node_names=["images"],
            net_input_shapes={"images": [1, 3, 640, 640]},
        )

    har_path = f"{model_name}.har"
    runner.save_har(har_path)
    print(f"✓ Parsed HAR saved to {har_path}")

    print("[2/3] Quantizing & optimizing model with Milma calibration dataset...")
    if os.path.exists(args.alls):
        runner.load_model_script(args.alls)
    calib_data = load_calibration_images(args.calib_dir, max_images=args.max_calib)
    runner.optimize(calib_data)
    q_har_path = f"{model_name}_quantized.har"
    runner.save_har(q_har_path)
    print(f"✓ Quantized HAR saved to {q_har_path}")

    print("[3/3] Compiling to Hailo-8L HEF binary (~3-5 minutes)...")
    hef_bytes = runner.compile()
    with open(args.output, "wb") as f:
        f.write(hef_bytes)
    print(f"✓ SUCCESS! Compiled Hailo-8L HEF saved to: {args.output} ({len(hef_bytes) / 1e6:.2f} MB)")
    print("  Copy this file to ~/Crate-Counting-System/milma_best.hef on your Raspberry Pi 5 and restart milma-vision.service!")


if __name__ == "__main__":
    main()
