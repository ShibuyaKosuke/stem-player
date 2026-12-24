"""テスト用の huggingface_hub の代わり。モデルは保存済みということにして、通信しない（本物での確認は tests/test_model_download.py）。"""


def snapshot_download(name, **options):
    return name


def get_cached_repo_tree(name):
    return []
