"""Download optional local detector, OCR, and font-classifier models."""

import argparse
from pathlib import Path


MODEL_ROOT = Path(__file__).resolve().parents[1] / "vendor" / "png2clip" / "models"
MODELS = {
    "koharu": ("mayocream/koharu-layout-highres", "koharu-layout-highres",
               ("model.safetensors", "config.json", "LICENSE", "NOTICE")),
    "rtdetr": ("aoiandroid/rtdetrv4-x-manga109s_v2", "rtdetrv4-x-manga109s_v2",
               ("model.onnx",)),
    "hayai": ("JustANormalTinkerer/hayai-ocr-v2.7-supernova", "hayai-ocr-v2.7-supernova",
              ("model.safetensors", "config.json", "siglip2_config.json", "tokenizer.json",
               "tokenizer_config.json", "processor_config.json", "preprocessor_config.json",
               "configuration_hayai.py", "modeling_hayai.py", "processing_hayai.py")),
    "yuzumarker": ("mayocream/yuzumarker-fontdetection", "yuzumarker-fontdetection",
                    ("model.safetensors", "kernels.json", "LICENSE")),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="*", choices=tuple(MODELS),
                        help="Omit to download all four models")
    args = parser.parse_args()
    from huggingface_hub import hf_hub_download

    for name in args.models or MODELS:
        repository, folder, filenames = MODELS[name]
        destination = MODEL_ROOT / folder
        destination.mkdir(parents=True, exist_ok=True)
        for filename in filenames:
            hf_hub_download(repository, filename, local_dir=destination)
        print(f"Ready: {name} -> {destination}")


if __name__ == "__main__":
    main()
