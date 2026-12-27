# SPDX-License-Identifier: GPL-3.0-or-later
"""结构自检：不需要 Blender，纯 Python 就能跑。

    python tests/check_structure.py

检查三件事：

1. 根目录只允许出现白名单文件（防止模块又被堆回仓库根）。
2. 每个 ``from .`` / ``from ..`` 相对导入都能解析到真实存在的模块。
3. 相对导入里点名的属性在目标模块的顶层有定义（函数/类/赋值/导入）。

退出码 0 表示结构干净；非 0 时逐条打印问题。
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Windows 控制台默认 GBK，中文提示会变乱码。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

# 扩展根目录的固定内容：Blender 要求 manifest 与 __init__.py 紧贴源码根，
# api.py 是对外自动化入口（README 与 tests 都按 <addon>.api 引用）。
ALLOWED_ROOT_FILES = {
    "__init__.py",
    "api.py",
    "blender_manifest.toml",
    "README.md",
    "AGENTS.md",
    ".gitignore",
}
ALLOWED_ROOT_DIRS = {"core", "ui", "xr", "tests", "dist", ".git", "__pycache__", ".idea", ".vscode"}

SKIP_DIRS = {".git", "dist", "__pycache__", ".idea", ".vscode"}


def iter_py(root):
    for path in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        yield path


def package_of(path):
    """返回模块所属包（相对仓库根的组件元组）；根目录文件属于包本身。"""
    parts = path.relative_to(ROOT).parts[:-1]
    return parts


def module_exists(parts):
    if not parts:
        return (ROOT / "__init__.py").is_file()
    base = ROOT.joinpath(*parts)
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def top_level_names(path):
    """模块顶层绑定的名字（函数、类、赋值、导入、子模块）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def resolve(module_parts, level, from_module):
    """把 ``from ..x import y`` 解析成绝对模块组件。"""
    base = list(module_parts)
    for _ in range(level - 1):
        if not base:
            return None
        base.pop()
    if from_module:
        base.extend(from_module.split("."))
    return tuple(base)


def check():
    problems = []

    for entry in ROOT.iterdir():
        name = entry.name
        if entry.is_dir():
            if name not in ALLOWED_ROOT_DIRS:
                problems.append(f"根目录多出目录：{name}/")
        elif name not in ALLOWED_ROOT_FILES:
            problems.append(f"根目录多出文件：{name}")

    for path in iter_py(ROOT):
        rel = path.relative_to(ROOT)
        pkg = package_of(path)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.level:
                continue
            target = resolve(pkg, node.level, node.module)
            if target is None:
                problems.append(f"{rel}:{node.lineno} 相对导入越界：level={node.level}")
                continue
            if not module_exists(target):
                problems.append(
                    f"{rel}:{node.lineno} 找不到模块：{'.'.join(target) or '<root>'}"
                )
                continue
            if node.module and not node.names:
                continue
            if target:
                base = ROOT.joinpath(*target)
                target_path = base.with_suffix(".py") if base.with_suffix(".py").is_file() else base / "__init__.py"
            else:
                target_path = ROOT / "__init__.py"
            available = top_level_names(target_path)
            for alias in node.names:
                if alias.name == "*":
                    continue
                child = tuple(target) + tuple(alias.name.split("."))
                if alias.name not in available and not module_exists(child):
                    problems.append(
                        f"{rel}:{node.lineno} 目标模块 {'/'.join(target) or '<root>'} "
                        f"没有顶层名字 {alias.name!r}"
                    )
    return problems


def main():
    problems = check()
    if problems:
        for line in problems:
            print("FAIL " + line)
        print(f"{len(problems)} 个结构问题")
        return 1
    print("STRUCTURE_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
