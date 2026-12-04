# -*- coding: utf-8 -*-
"""JDK / lz4-java 实际跑出来的标准答案（不是手算的），测试拿它当裁判。

MUTF8   java.io.DataOutputStream.writeUTF（Minecraft 写 NBT 字符串用的就是它），去掉前 2 字节长度
LZ4_*   net.jpountz.lz4.LZ4BlockOutputStream 默认构造（at.yawk.lz4:lz4-java:1.9.0）

重新生成：写个小 Java 程序（java Xxx.java 单文件即可）把上面两个类跑一遍，把字节按十六进制贴回来。
"""

# (Python 字符串, MUTF-8 字节的十六进制)
MUTF8 = [
    ('', ''),
    ('plain', '706c61696e'),
    ('\x00', 'c080'),
    ('a\x00b', '61c08062'),
    ('\xe9', 'c3a9'),
    ('\u07ff', 'dfbf'),
    ('\u0800', 'e0a080'),
    ('\uffff', 'efbfbf'),
    ('\U0001f600 emoji', 'eda0bdedb88020656d6f6a69'),
    ('\u4e2d\u6587', 'e4b8ade69687'),
    ('\ud800', 'eda080'),
    ('\udc00x', 'edb08078'),
    ('a\U0001f600b\x00c\u4e2d', '61eda0bdedb88062c08063e4b8ad'),
]

# LZ4Block 的明文：
#   A = ('minecraft:stone ' * 200)[:3000]            可压缩，单块
#   B = 120 个随机字节（下面 LZ4_B_IN）               压不动，走 RAW 块
#   C = bytes((i * 7) % 251 for i in range(150000))   跨 64KiB 边界，共 3 块
#   D = 空                                            只有结束块

LZ4_A_OUT = (
    '4c5a34426c6f636b2626000000b80b00008c011e0cff016d696e6563726166743a73746f6e65201000ffffffffffffff'
    'ffffffff9b5065637261664c5a34426c6f636b16000000000000000000000000'
)
LZ4_B_IN = (
    '359d41baf78afe0de1bbe7ae28c0450ce43c084f4bbb2bf1839dee466d852cb5be6a61aa9a0c6117bd6743e7dc978573'
    '998e685e885cb361f86c974620bebfb01100b276545718c30f406cc8e3a188fff11059eb6fbce62655dfbd6f83b89670'
    'd6d9f9bf52d83deedc0bf66205835ccc16ad682d8c478a26'
)
LZ4_B_OUT = (
    '4c5a34426c6f636b167800000078000000ab416b09359d41baf78afe0de1bbe7ae28c0450ce43c084f4bbb2bf1839dee'
    '466d852cb5be6a61aa9a0c6117bd6743e7dc978573998e685e885cb361f86c974620bebfb01100b276545718c30f406c'
    'c8e3a188fff11059eb6fbce62655dfbd6f83b89670d6d9f9bf52d83deedc0bf66205835ccc16ad682d8c478a264c5a34'
    '426c6f636b16000000000000000000000000'
)
LZ4_C_OUT = (
    '4c5a34426c6f636b260502000000000100063a7e0dffec00070e151c232a31383f464d545b626970777e858c939aa1a8'
    'afb6bdc4cbd2d9e0e7eef501080f161d242b323940474e555c636a71787f868d949ba2a9b0b7bec5ccd3dae1e8eff602'
    '0910171e252c333a41484f565d646b727980878e959ca3aab1b8bfc6cdd4dbe2e9f0f7030a11181f262d343b42495057'
    '5e656c737a81888f969da4abb2b9c0c7ced5dce3eaf1f8040b121920272e353c434a51585f666d747b828990979ea5ac'
    'b3bac1c8cfd6dde4ebf2f9050c131a21282f363d444b525960676e757c838a91989fa6adb4bbc2c9d0d7dee5ecf3fa06'
    '0d141b222930373e454c535a61686f767d848b9299a0a7aeb5bcc3cad1d8dfe6edf4fb00ffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffec508c939aa1a84c5a34426c6f636b2605020000000001001b7bd10effecafb6bdc4cbd2d9e0e7eef501080f16'
    '1d242b323940474e555c636a71787f868d949ba2a9b0b7bec5ccd3dae1e8eff6020910171e252c333a41484f565d646b'
    '727980878e959ca3aab1b8bfc6cdd4dbe2e9f0f7030a11181f262d343b424950575e656c737a81888f969da4abb2b9c0'
    'c7ced5dce3eaf1f8040b121920272e353c434a51585f666d747b828990979ea5acb3bac1c8cfd6dde4ebf2f9050c131a'
    '21282f363d444b525960676e757c838a91989fa6adb4bbc2c9d0d7dee5ecf3fa060d141b222930373e454c535a61686f'
    '767d848b9299a0a7aeb5bcc3cad1d8dfe6edf400070e151c232a31383f464d545b626970777e858c939aa1a8fb00ffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffec5040474e555c4c5a34426c6f636b264f010000f04900009dddc00affec636a71787f'
    '868d949ba2a9b0b7bec5ccd3dae1e8eff6020910171e252c333a41484f565d646b727980878e959ca3aab1b8bfc6cdd4'
    'dbe2e9f0f7030a11181f262d343b424950575e656c737a81888f969da4abb2b9c0c7ced5dce3eaf1f8040b121920272e'
    '353c434a51585f666d747b828990979ea5acb3bac1c8cfd6dde4ebf2f9050c131a21282f363d444b525960676e757c83'
    '8a91989fa6adb4bbc2c9d0d7dee5ecf3fa060d141b222930373e454c535a61686f767d848b9299a0a7aeb5bcc3cad1d8'
    'dfe6edf400070e151c232a31383f464d545b626970777e858c939aa1a8afb6bdc4cbd2d9e0e7eef501080f161d242b32'
    '3940474e555cfb00ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
    'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff265020272e353c4c5a34426c6f636b'
    '16000000000000000000000000'
)
LZ4_D_OUT = (
    '4c5a34426c6f636b16000000000000000000000000'
)
