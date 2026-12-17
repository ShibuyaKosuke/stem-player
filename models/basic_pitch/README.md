# Basic Pitch のモデル

`nmp.onnx` は [Basic Pitch](https://github.com/spotify/basic-pitch)（Spotify、v0.4.0）の学習済みモデル
（`basic_pitch/saved_models/icassp_2022/nmp.onnx`）をそのまま取り込んだものです。
ライセンスは Apache License 2.0（[LICENSE](LICENSE)）です。

Basic Pitch
Copyright 2022 Spotify AB

`tab.py` の音符の取り出し（`decode`）は、Basic Pitch の `note_creation.py` を元に numpy だけで書き直したものです。
パッケージごと入れると TensorFlow などの大きな依存が付いてくるため、モデルと必要な処理だけを使っています。
