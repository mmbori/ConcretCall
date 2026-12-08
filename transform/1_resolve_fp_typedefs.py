#!/usr/bin/env python3
"""
typedef_inline.py

Traverse the entire project and inline function pointer typedefs only.
Simple typedefs are preserved.
"""

import os
import sys
import re
import json
import argparse
from typing import Dict


def iter_target_files(source_dir: str):
    """
    Traverse project tree and yield source files
    """
    for dirpath, _, filenames in os.walk(source_dir):
        for fn in filenames:
            if fn.endswith((".c", ".h", ".in", ".cc")):
                yield os.path.join(dirpath, fn)


class TypedefResolver:
    def __init__(self, source_dir: str, dry_run: bool = True):
        self.source_dir = source_dir
        self.dry_run = dry_run

        self.function_pointer_templates: Dict[str, str] = {}
        self.function_type_templates: Dict[str, tuple] = {}

        self.files_modified = 0
        self.replacements_made = 0

    # ================================
    # Parsing Stage
    # ================================

    def parse_typedef_function_pointer(self, content: str):
        """
        Parse function pointer typedefs and build templates
        """

        pattern1 = r'typedef\s+([\w\s]+?\s*\**)\s*\(\s*\*\s*(\w+)\s*\)\s*\(([^;]*?)\)\s*;'

        for match in re.finditer(pattern1, content, re.DOTALL):
            return_type = re.sub(r'\s+', ' ', match.group(1).strip())
            name = match.group(2).strip()
            params = re.sub(r'\s+', ' ', match.group(3).strip())

            template = f"{return_type} (*{name})({params})"
            self.function_pointer_templates[name] = template

        pattern2 = r'typedef\s+([\w\s]+?\s*\**)\s*\(\s*(\w+)\s*\)\s*\(([^;]*?)\)\s*;'

        for match in re.finditer(pattern2, content, re.DOTALL):
            full = match.group(0)

            if re.search(r'\(\s*\*\s*\w+\s*\)', full):
                continue

            return_type = re.sub(r'\s+', ' ', match.group(1).strip())
            name = match.group(2).strip()
            params = re.sub(r'\s+', ' ', match.group(3).strip())

            self.function_type_templates[name] = (return_type, params)

    def parse_typedef_function_type(self, content: str):
        """
        Parse non-pointer function typedefs
        """

        pattern = r'typedef\s+([\w\s\*]+?)\s+(\w+)\s*\(([^)]*)\)\s*;'

        for match in re.finditer(pattern, content, re.DOTALL):
            full = match.group(0)

            if '(*' in full or re.search(r'\(\s*\w+\s*\)\s*\(', full):
                continue

            return_type = match.group(1).strip()
            name = match.group(2).strip()
            params = re.sub(r'\s+', ' ', match.group(3).strip())

            if name not in self.function_type_templates:
                self.function_type_templates[name] = (return_type, params)

    def collect_all_typedefs(self):
        """
        Stage 1: Collect typedef information
        """
        for path in iter_target_files(self.source_dir):
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()

                content = re.sub(r'/\*.*?\*/', '', content, flags=re.DOTALL)
                content = re.sub(r'//.*?$', '', content, flags=re.MULTILINE)

                self.parse_typedef_function_pointer(content)
                self.parse_typedef_function_type(content)

            except Exception as e:
                print(f"[WARN] {path}: {e}")

    # ================================
    # Replacement Stage
    # ================================

    def replace_function_pointer_typedef(self, content: str):
        modified = content
        count = 0

        for name, template in self.function_pointer_templates.items():
            pattern = r'\b' + re.escape(name) + r'\s+(\w+)\s*([;,\)])'

            def repl(m):
                var = m.group(1)
                term = m.group(2)
                return template.replace(f"(*{name})", f"(*{var})") + term

            matches = list(re.finditer(pattern, modified))
            if matches:
                modified = re.sub(pattern, repl, modified)
                count += len(matches)

        return modified, count

    def replace_function_type_typedef(self, content: str):
        modified = content
        count = 0

        for name, (ret, params) in self.function_type_templates.items():
            pattern1 = r'\b' + re.escape(name) + r'\s*\*\s*(\w+)\s*([;,\)])'

            def repl1(m):
                return f"{ret} (*{m.group(1)})({params})" + m.group(2)

            matches = list(re.finditer(pattern1, modified))
            if matches:
                modified = re.sub(pattern1, repl1, modified)
                count += len(matches)

        return modified, count

    def process_file(self, path: str):
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            original = f.read()

        modified = original
        total = 0

        modified, c1 = self.replace_function_pointer_typedef(modified)
        modified, c2 = self.replace_function_type_typedef(modified)

        total = c1 + c2

        if modified != original:
            if not self.dry_run:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(modified)

            self.files_modified += 1
            self.replacements_made += total

    def process_all_files(self):
        """
        Stage 2: Apply replacements
        """
        for path in iter_target_files(self.source_dir):
            self.process_file(path)

    # ================================
    # Pipeline
    # ================================

    def run(self):
        print("[*] Collecting typedefs...")
        self.collect_all_typedefs()

        print("[*] Replacing typedef usage...")
        self.process_all_files()

        print("\n===== Summary =====")
        print(f"Function pointer typedefs: {len(self.function_pointer_templates)}")
        print(f"Function type typedefs: {len(self.function_type_templates)}")
        print(f"Files modified: {self.files_modified}")
        print(f"Total replacements: {self.replacements_made}")


# =====================================================
# Entry Point
# =====================================================

def main():
    parser = argparse.ArgumentParser(
        description="Inline function pointer typedefs while preserving simple typedefs"
    )

    parser.add_argument("source_dir", help="Target source directory")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Apply changes (default: dry run)"
    )

    args = parser.parse_args()

    if not os.path.isdir(args.source_dir):
        print(f"Error: {args.source_dir} is not a directory")
        sys.exit(1)

    if args.execute:
        print("\nWARNING: Source files will be modified.")
        resp = input("Continue? (yes/no): ")
        if resp.lower() != "yes":
            print("Aborted.")
            return

    dry_run = not args.execute

    resolver = TypedefResolver(args.source_dir, dry_run=dry_run)
    resolver.run()


if __name__ == "__main__":
    main()
