#!/usr/bin/env python3
"""
Compile milma_best.onnx -> milma_best.hef for Raspberry Pi AI HAT+ (Hailo-8L 13 TOPS)
=====================================================================================
Run inside a Python 3.10 x86_64 Linux environment with Hailo Dataflow Compiler 3.x.

Usage:
    python3 compile_milma_hef.py \
        --onnx ../milma_best.onnx \
        --calib-dir calib_images \
        --output milma_best.hef
"""

import argparse
import glob
import json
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


def detect_yolov8_head_layers(hn: dict, num_classes: int = 5, imgsz: int = 640) -> dict:
    """Auto-detect translated Hailo reg (64ch) & cls (num_classes ch) layers per stride."""
    by_stride = {}
    valid_dims = {imgsz // 8, imgsz // 16, imgsz // 32}

    for lname, layer in hn["layers"].items():
        if layer.get("type") == "output_layer":
            continue
        out_shapes = layer.get("output_shapes", [])
        if not out_shapes:
            continue
        shape = out_shapes[0]
        if len(shape) == 4 and shape[1] in valid_dims and shape[3] in (64, num_classes):
            out_targets = layer.get("output", [])
            if any(hn["layers"].get(t, {}).get("type") == "output_layer" for t in out_targets):
                stride = imgsz // shape[1]
                by_stride.setdefault(stride, {})
                if shape[3] == 64:
                    by_stride[stride]["reg"] = lname
                elif shape[3] == num_classes:
                    by_stride[stride]["cls"] = lname

    if set(by_stride.keys()) != {8, 16, 32}:
        raise RuntimeError(f"Could not auto-detect all 3 YOLOv8s head strides (8, 16, 32): found {by_stride}")
    return by_stride


def main():
    os.environ.setdefault("USER", "colab")
    parser = argparse.ArgumentParser(description="Compile Milma YOLOv8s ONNX to Hailo-8L HEF")
    parser.add_argument("--onnx", default="../milma_best.onnx", help="Path to milma_best.onnx")
    parser.add_argument("--calib-dir", default="calib_images", help="Calibration images folder")
    parser.add_argument("--output", default="milma_best.hef", help="Output HEF path")
    parser.add_argument("--classes", type=int, default=5, help="Number of classes (5 for Milma)")
    parser.add_argument("--max-calib", type=int, default=64, help="Calibration image count")
    parser.add_argument("--opt-level", type=int, default=1, help="Hailo optimization level (1=fast CPU, 2=GPU)")
    parser.add_argument("--nms-score-th", type=float, default=0.20, help="HEF built-in NMS score threshold (runtime slider filters above this)")
    parser.add_argument("--nms-iou-th", type=float, default=0.48, help="HEF built-in NMS IoU threshold (0.48 balances tight 22-pouch recall and zero double-boxes)")
    args = parser.parse_args()

    from hailo_sdk_client import ClientRunner

    model_name = "milma_yolov8s"
    runner = ClientRunner(hw_arch="hailo8l")

    print(f"[1/3] Parsing ONNX model: {args.onnx} (hw_arch=hailo8l)...")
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

    har_path = f"{model_name}.har"
    runner.save_har(har_path)
    print(f"✓ Parsed HAR saved to {har_path}")

    # Dynamically generate valid Hailo NMS JSON + .alls script matching exact translated layer names
    hn = runner.get_hn_dict()
    by_stride = detect_yolov8_head_layers(hn, num_classes=args.classes, imgsz=640)
    print("✓ Detected YOLOv8s head layers:", json.dumps(by_stride, indent=2))

    nms_json_path = "milma_nms.json"
    nms_cfg = {
        "nms_scores_th": float(args.nms_score_th),
        "nms_iou_th": float(args.nms_iou_th),
        "image_dims": [640, 640],
        "max_proposals_per_class": 100,
        "classes": args.classes,
        "regression_length": 16,
        "background_removal": False,
        "background_removal_index": 0,
        "bbox_decoders": [
            {
                "name": f"bbox_decoder_s{s}",
                "stride": s,
                "reg_layer": by_stride[s]["reg"],
                "cls_layer": by_stride[s]["cls"],
            }
            for s in (8, 16, 32)
        ],
    }
    with open(nms_json_path, "w") as f:
        json.dump(nms_cfg, f, indent=2)

    alls_path = "milma_yolov8s_auto.alls"
    alls_lines = [
        "normalization1 = normalization([0.0, 0.0, 0.0], [255.0, 255.0, 255.0])",
        f"change_output_activation({by_stride[8]['cls'].split('/')[-1]}, sigmoid)",
        f"change_output_activation({by_stride[16]['cls'].split('/')[-1]}, sigmoid)",
        f"change_output_activation({by_stride[32]['cls'].split('/')[-1]}, sigmoid)",
        f'nms_postprocess("{nms_json_path}", meta_arch=yolov8, engine=cpu)',
        f"model_optimization_flavor(optimization_level={args.opt_level}, compression_level=0)",
    ]
    with open(alls_path, "w") as f:
        f.write("\n".join(alls_lines) + "\n")
    print("✓ Generated Hailo model script:\n" + "\n".join("  " + l for l in alls_lines))

    print("[2/3] Optimizing & INT8 quantizing with Milma calibration dataset...")
    runner.load_model_script(alls_path)
    calib_data = load_calibration_images(args.calib_dir, max_images=args.max_calib)
    runner.optimize(calib_data)
    q_har_path = f"{model_name}_quantized.har"
    runner.save_har(q_har_path)
    print(f"✓ Quantized HAR saved to {q_har_path}")

    print("[3/3] Compiling to Hailo-8L HEF binary (~3-6 minutes)...")
    hef_bytes = runner.compile()
    with open(args.output, "wb") as f:
        f.write(hef_bytes)
    print(f"✓ SUCCESS! Compiled Hailo-8L HEF saved to: {args.output} ({len(hef_bytes) / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
