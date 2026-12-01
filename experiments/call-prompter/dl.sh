#!/bin/bash
# Скачивание открытых моделей для прототипа (ревизии закреплены).
cd "$(dirname "$0")/models"
get() { curl -fL --retry 4 -C - -s -S -o "$2" "https://huggingface.co/$1"; echo "$(date '+%T') $2 $(stat -f%z "$2")"; }
get Phonikud/phonikud-onnx/resolve/b806189fe1fc0085b1012b7560ffb5e8ecfd72a2/phonikud-1.0.int8.onnx phonikud/phonikud-1.0.int8.onnx
E=Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78
for f in onnx/model_int8.onnx tokenizer.json config.json tokenizer_config.json special_tokens_map.json; do get $E/$f e5-small/$f; done
M=Xenova/paraphrase-multilingual-MiniLM-L12-v2/resolve/2c4055b12046f11709e9df2c122e59ffbdc2f900
for f in onnx/model_int8.onnx tokenizer.json config.json tokenizer_config.json special_tokens_map.json; do get $M/$f minilm/$f; done
echo DONE
