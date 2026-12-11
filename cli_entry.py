# -*- coding: utf-8 -*-
"""
命令行入口（打包为 jbcli.exe）
================================================
图形版是 Windows 子系统程序，没有控制台，打印出来的内容用户看不到；
所以单独打一个控制台版，供批处理、管道和脚本调用。

    jbcli 输入.json -o 输出.json --indent 4
    type a.json | jbcli --minify
    jbcli --diff 旧.json 新.json
"""
import sys

from json_beautifier import _stdin_available, run_cli


def main() -> int:
    args = sys.argv[1:]
    if not args and not _stdin_available():
        print("JsonPro · 命令行版")
        print("  用法：jbcli 文件.json [选项]")
        print("        type a.json | jbcli -")
        print("        jbcli --help     查看全部选项")
        return 2
    return run_cli(args)


if __name__ == "__main__":
    sys.exit(main())
