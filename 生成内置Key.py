# -*- coding: utf-8 -*-
"""构建时把 MCTOOL_CF_KEY 与 CurseForge 中转默认值写成
`Minecraft迁移工具/utils/_build_seed.py`。

由 `打包_命令行.bat` 调用（也可以手动跑）：

    set MCTOOL_CF_KEY=你的key
    set MCTOOL_CF_PROXY_URL=https://xxx.workers.dev
    set MCTOOL_CF_PROXY_TOKEN=48位随机串
    python 生成内置Key.py

写进去的**不是明文** —— 是 `utils.secrets.打包用_编码()` 编出来的 BLOB（XOR + base64），
所以拿 `strings` 在打出来的 exe 里搜 key 是搜不到的。

⚠ 这不是加密：算法和盐都写在 utils/secrets.py 里、仓库也是公开的，读一眼代码就能还原。
它挡的只是"搜一下就完事"的那一档，别把安全性寄托在它上面（详见 secrets.py 顶部）。

两类值：
  · MCTOOL_CF_KEY        内置 CurseForge Key —— 只给维护者私有构建，**不要分发**；
  · MCTOOL_CF_PROXY_URL + MCTOOL_CF_PROXY_TOKEN
                          内置 Cloudflare 中转默认值 —— 可以随发布版分发：
                          真实 Key 只存在 Worker 的 Secret 里，这里只是 Worker 地址
                          和 APP_TOKEN（程序开源，它本来就能被反编译出来，只挡顺手滥用）。
两个中转变量要一起设。缺一项会停止构建，避免默认中转悄悄缺失。

都没设时会把旧文件删掉，也就是构建出一个"既没有内置 key 也没有内置中转"的包。
"""
import os
import sys
import tempfile
from pathlib import Path

根 = Path(__file__).resolve().parent
项目 = 根 / "Minecraft迁移工具"
种子文件 = 项目 / "utils" / "_build_seed.py"

sys.path.insert(0, str(项目))

头部 = (
    "# 构建时自动生成，**不要提交**（已在 .gitignore 里）。\n"
    "# 内容是内置 CurseForge Key / 中转默认值的混淆形态，解码见 utils/secrets.py 的 _解()。\n"
    "# 生成者：仓库根的 生成内置Key.py（打包_命令行.bat 会调它）；源头：环境变量\n"
    "# MCTOOL_CF_KEY / MCTOOL_CF_PROXY_URL / MCTOOL_CF_PROXY_TOKEN。\n"
)


def 组装种子(key="", proxy_url="", proxy_token=""):
    """返回 (种子文件文本, 摘要文字)；什么都没配返回 ("", "")。

    每一段编码后都自检能解回原样，对不上就抛异常 —— 宁可不出包，
    也别出一个"key/中转永远无效"的包。
    """
    from utils import secrets                     # 编码/解码全项目只有这一份实现
    key = secrets.clean(key)
    proxy_url = secrets.clean(proxy_url).rstrip("/")
    proxy_token = secrets.clean(proxy_token)
    if key and (not key.isascii() or not key.isprintable()):
        raise ValueError("无效的 CurseForge Key")
    if bool(proxy_url) != bool(proxy_token):
        raise ValueError("中转地址和令牌必须一起设置")
    if proxy_url and secrets.proxy_error(proxy_url, proxy_token):
        raise ValueError("无效的中转地址或令牌")
    行 = []
    摘要 = []
    if key:
        blob = secrets.打包用_编码(key)
        if not blob or secrets._解(blob) != key:
            raise ValueError("key 编码/解码自检失败")
        行.append('BLOB = "%s"' % blob)
        摘要.append("key 指纹 %s" % secrets.fingerprint(key))
    if proxy_url and proxy_token:
        url_blob = secrets.打包用_编码(proxy_url)
        tok_blob = secrets.打包用_编码(proxy_token)
        if not url_blob or secrets._解(url_blob) != proxy_url:
            raise ValueError("中转地址编码/解码自检失败")
        if not tok_blob or secrets._解(tok_blob) != proxy_token:
            raise ValueError("中转 token 编码/解码自检失败")
        行.append('PROXY_URL_BLOB = "%s"' % url_blob)
        行.append('PROXY_TOKEN_BLOB = "%s"' % tok_blob)
        摘要.append("中转 token 指纹 %s" % secrets.fingerprint(proxy_token))
    if not 行:
        return "", ""
    return 头部 + "\n".join(行) + "\n", "，".join(摘要)


def 清理种子():
    """只清理由构建器生成的模块及其字节码，不接触其他缓存。"""
    cache = 种子文件.parent / "__pycache__"
    if cache.is_symlink() or cache.is_junction():
        raise OSError("Unexpected cache directory")
    种子文件.unlink(missing_ok=True)
    种子文件.with_suffix(".pyc").unlink(missing_ok=True)
    if cache.exists():
        for item in cache.iterdir():
            if item.name.startswith(种子文件.stem + ".") and item.suffix == ".pyc":
                item.unlink()


def _写种子(文本):
    fd, name = tempfile.mkstemp(dir=种子文件.parent, prefix=".build-seed-", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(文本)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, 种子文件)
    finally:
        temp.unlink(missing_ok=True)


def main(*, cleanup=False):
    try:
        # 先删再导入 utils.secrets，避免读入上次构建的旧模块。
        清理种子()
        if cleanup:
            return 0
        from utils import secrets
        key = secrets.clean(os.environ.get("MCTOOL_CF_KEY"))
        url = secrets.clean(os.environ.get("MCTOOL_CF_PROXY_URL")).rstrip("/")
        tok = secrets.clean(os.environ.get("MCTOOL_CF_PROXY_TOKEN"))
        if bool(url) != bool(tok):
            print("[proxy] MCTOOL_CF_PROXY_URL 和 MCTOOL_CF_PROXY_TOKEN 必须一起设，已停止打包。")
            return 1
        文本, 摘要 = 组装种子(key, url, tok)
        if 文本:
            _写种子(文本)
            print("[key] 已写入 utils/%s（%s）" % (种子文件.name, 摘要))
        else:
            print("[key] 本次构建不含内置 Key 或中转。")
        return 0
    except Exception as error:
        print("[key] 构建配置处理失败（%s），已停止打包。" % type(error).__name__)
        try:
            清理种子()
        except OSError:
            print("[key] 清理失败，请检查 utils 目录的写权限和占用情况。")
        return 1


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clean", action="store_true", help="只清理生成的模块和缓存")
    sys.exit(main(cleanup=parser.parse_args().clean))
