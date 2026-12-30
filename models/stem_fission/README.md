# Stem Fission

「最高音質」の分割に使う [Stem Fission](https://github.com/facebookresearch/stem-fission)（Meta、v1.0.0、コミット 68b464e）の推論のコードです。
`stem_fission/` の `.py` を、そのまま（1文字も変えずに）取り込んでいます。入れていないのは、コマンドの入り口（`cli.py`）だけです。

コードと学習済みの重みのライセンスは MIT License（[LICENSE](LICENSE)）です。重みのうち音声エンコーダーは PupuM2D を元にしていて、
その MIT License（[LICENSE_PupuM2D](LICENSE_PupuM2D)）も適用されます。重み（v1-Small、約1.8GB）はアプリに入れず、初めて使うときに
[Hugging Face](https://huggingface.co/facebook/stem-fission) から取ってきます。

`fission.py` の、Mac の GPU で少ないメモリで動かす工夫（`save_memory`）は、
[cocktailpeanut/stem-fission.pinokio](https://github.com/cocktailpeanut/stem-fission.pinokio)（MIT License、[LICENSE_pinokio](LICENSE_pinokio)）にならったものです。

## パッケージとして入れない理由

配布元の `pyproject.toml` は PyTorch 2.11 以降と TorchCodec を求めますが、このアプリは Demucs のために PyTorch 2.8 に固定しています。
使っている機能は 2.8 にもあり、2.8 と 2.11 で同じ結果になることを確かめています（CPU、乱数の重み）。TorchCodec は、WAV のほかを読むときにだけ使うので、要りません。

新しい版に替えるときは、同じ `.py` を上書きして、`tests/test_fission.py` を PyTorch のある環境で動かしてください。
