#!/usr/bin/env python3
"""
Script that reads compile_commands.json and generates
preprocessed outputs (.i files) for each .c file using
the exact compilation options.

Usage:
    python preprocess_from_compile_commands.py compile_commands.json -o output_dir
    python preprocess_from_compile_commands.py compile_commands.json -o output_dir --root-dir /path/to/project
    python preprocess_from_compile_commands.py compile_commands.json -o output_dir --exclude build --exclude test
    python preprocess_from_compile_commands.py compile_commands.json -o output_dir --keep-structure
"""

import json
import subprocess
import os
import sys
import argparse
import shlex
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed


def parse_compile_commands(json_path: str) -> list[dict]:
    """Parse compile_commands.json file"""
    with open(json_path, 'r', encoding='utf-8') as f:
        return json.load(f)


def convert_to_preprocess_command(entry: dict, output_dir: str, keep_structure: bool, base_dir: str = None) -> dict:
    """
    Convert a compilation command into a preprocessing command
    
    Conversion rules:
    - Replace -c flag with -E (preprocessing only)
    - Change output file to .i extension
    - Redirect output to the specified directory
    """
    command = entry.get('command', '')
    directory = entry.get('directory', '')
    source_file = entry.get('file', '')
    
    # Handle cases where "command" is missing but "arguments" exists
    if not command and 'arguments' in entry:
        command = ' '.join(shlex.quote(arg) for arg in entry['arguments'])
    
    if not command or not source_file:
        return None
    
    # Process only .c files
    if not source_file.endswith('.c'):
        return None
    
    # Tokenize the command
    try:
        tokens = shlex.split(command)
    except ValueError as e:
        print(f"  [Warning] Failed to parse command: {source_file} - {e}")
        return None
    
    new_tokens = []
    skip_next = False
    output_file = None
    
    for i, token in enumerate(tokens):
        if skip_next:
            skip_next = False
            continue
        
        # Replace -c with -E
        if token == '-c':
            new_tokens.append('-E')
        
        # Handle output flag
        elif token == '-o':
            new_tokens.append('-o')
            if i + 1 < len(tokens):
                if keep_structure and base_dir:
                    # Preserve relative source path
                    rel_path = os.path.relpath(source_file, base_dir)
                    output_file = os.path.join(output_dir, rel_path.replace('.c', '.i'))
                else:
                    # Flat structure
                    base_name = os.path.basename(source_file).replace('.c', '.i')
                    output_file = os.path.join(output_dir, base_name)
                
                new_tokens.append(output_file)
                skip_next = True
        
        # Handle concatenated -o form (e.g., -ofile.o)
        elif token.startswith('-o') and len(token) > 2:
            if keep_structure and base_dir:
                rel_path = os.path.relpath(source_file, base_dir)
                output_file = os.path.join(output_dir, rel_path.replace('.c', '.i'))
            else:
                base_name = os.path.basename(source_file).replace('.c', '.i')
                output_file = os.path.join(output_dir, base_name)
            new_tokens.append(f'-o{output_file}')
        
        else:
            new_tokens.append(token)
    
    # Add output option if not present
    if output_file is None:
        if keep_structure and base_dir:
            rel_path = os.path.relpath(source_file, base_dir)
            output_file = os.path.join(output_dir, rel_path.replace('.c', '.i'))
        else:
            base_name = os.path.basename(source_file).replace('.c', '.i')
            output_file = os.path.join(output_dir, base_name)
        new_tokens.extend(['-o', output_file])
    
    # Ensure -E is included (in case -c was absent)
    if '-E' not in new_tokens:
        new_tokens.insert(1, '-E')
    
    return {
        'source_file': source_file,
        'output_file': output_file,
        'command': new_tokens,
        'directory': directory
    }


def run_preprocess(task: dict, verbose: bool = False) -> tuple[str, bool, str]:
    """Execute preprocessing command"""
    source_file = task['source_file']
    output_file = task['output_file']
    command = task['command']
    directory = task['directory']
    
    # Create output directory if needed
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    
    try:
        result = subprocess.run(
            command,
            cwd=directory,
            capture_output=True,
            text=True,
            timeout=60
        )
        
        if result.returncode == 0:
            return (source_file, True, output_file)
        else:
            error_msg = result.stderr[:500] if result.stderr else "Unknown error"
            return (source_file, False, error_msg)
    
    except subprocess.TimeoutExpired:
        return (source_file, False, "Timeout (60s)")
    except Exception as e:
        return (source_file, False, str(e))


def find_project_base_dir(entries: list[dict]) -> str:
    """Estimate project base directory"""
    if not entries:
        return "/"
    
    # Collect all .c file paths
    source_files = [entry.get('file', '') for entry in entries if entry.get('file', '').endswith('.c')]
    
    if not source_files:
        return "/"
    
    # Find common path prefix
    common_path = os.path.commonpath(source_files)
    
    # If not a directory, return its parent
    if not os.path.isdir(common_path):
        common_path = os.path.dirname(common_path)
    
    return common_path


def main():
    parser = argparse.ArgumentParser(
        description='Generate preprocessed outputs using compile_commands.json',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    %(prog)s compile_commands.json -o preprocessed/
    %(prog)s build/compile_commands.json -o output/ --keep-structure
    %(prog)s compile_commands.json -o output/ -j 8 --verbose

    # Process only files under a specific root directory
    %(prog)s compile_commands.json -o output/ --root-dir /path/to/src

    # Exclude specific directories
    %(prog)s compile_commands.json -o output/ --exclude build --exclude test --exclude third_party

    # Combine root and exclusions
    %(prog)s compile_commands.json -o output/ --root-dir /project/src --exclude vendor --exclude generated
        """
    )

    parser.add_argument('compile_commands', help='Path to compile_commands.json')
    parser.add_argument('-o', '--output-dir', required=True, help='Output directory for preprocessed files')
    parser.add_argument('--root-dir', type=str, default=None,
                        help='Root directory for source filtering')
    parser.add_argument('--exclude', type=str, action='append', default=[],
                        dest='exclude_dirs',
                        help='Directories to exclude (can be repeated)')
    parser.add_argument('--keep-structure', action='store_true',
                        help='Preserve original source tree structure')
    parser.add_argument('-j', '--jobs', type=int, default=4,
                        help='Number of parallel jobs (default: 4)')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Verbose output')
    parser.add_argument('--dry-run', action='store_true',
                        help='Print commands without executing')
    parser.add_argument('--filter', type=str,
                        help='Regex filter for file paths')

    args = parser.parse_args()

    # Parse compile_commands.json
    if not os.path.exists(args.compile_commands):
        print(f"Error: File not found: {args.compile_commands}")
        sys.exit(1)

    print(f"[1/4] Loading compile_commands.json: {args.compile_commands}")
    entries = parse_compile_commands(args.compile_commands)
    print(f"      Found {len(entries)} entries")

    # Configure root directory
    if args.root_dir:
        root_dir = os.path.abspath(args.root_dir)
        if not os.path.isdir(root_dir):
            print(f"Error: Root directory not found: {root_dir}")
            sys.exit(1)
        print(f"      Root directory: {root_dir}")
    else:
        root_dir = None

    # Configure excluded directories
    exclude_dirs = [os.path.normpath(d) for d in args.exclude_dirs] if args.exclude_dirs else []
    if exclude_dirs:
        print(f"      Excluded directories: {', '.join(exclude_dirs)}")

    # Estimate base directory (used for --keep-structure)
    base_dir = root_dir if root_dir else find_project_base_dir(entries)
    print(f"      Project base directory: {base_dir}")

    # Create output directory
    output_dir = os.path.abspath(args.output_dir)
    os.makedirs(output_dir, exist_ok=True)
    print(f"      Output directory: {output_dir}")

    # Convert compilation commands into preprocessing commands
    print(f"\n[2/4] Converting preprocessing commands...")
    tasks = []
    file_filter = re.compile(args.filter) if args.filter else None

    skipped_root = 0
    skipped_exclude = 0
    skipped_filter = 0

    for entry in entries:
        # Process only .c files
        source_file = entry.get('file', '')
        if not source_file.endswith('.c'):
            continue

        source_file_abs = os.path.abspath(source_file)

        # Root directory filtering
        if root_dir:
            if not source_file_abs.startswith(root_dir + os.sep) and source_file_abs != root_dir:
                skipped_root += 1
                if args.verbose:
                    print(f"    [SKIP-ROOT] {source_file}")
                continue

        # Excluded-directory filtering
        skip_excluded = False
        for exclude_dir in exclude_dirs:
            # Match by absolute or relative path segment
            if exclude_dir in source_file_abs.split(os.sep):
                skip_excluded = True
                break
            # Check whether the exclude directory appears in the path
            if os.sep + exclude_dir + os.sep in source_file_abs:
                skip_excluded = True
                break
            if source_file_abs.endswith(os.sep + exclude_dir):
                skip_excluded = True
                break

        if skip_excluded:
            skipped_exclude += 1
            if args.verbose:
                print(f"    [SKIP-EXCLUDE] {source_file}")
            continue

        # Apply regex filter
        if file_filter and not file_filter.search(source_file):
            skipped_filter += 1
            continue

        task = convert_to_preprocess_command(
            entry,
            output_dir,
            args.keep_structure,
            base_dir
        )

        if task:
            tasks.append(task)

    print(f"      {len(tasks)} .c files scheduled for preprocessing")
    if skipped_root > 0:
        print(f"      Skipped outside root directory: {skipped_root}")
    if skipped_exclude > 0:
        print(f"      Skipped due to excluded directories: {skipped_exclude}")
    if skipped_filter > 0:
        print(f"      Skipped due to regex filter: {skipped_filter}")

    if not tasks:
        print("No files to process.")
        sys.exit(0)

    # Dry-run mode
    if args.dry_run:
        print(f"\n[DRY-RUN] Commands that would be executed:")
        for task in tasks:
            print(f"\nSource: {task['source_file']}")
            print(f"Output: {task['output_file']}")
            print(f"Command: {' '.join(shlex.quote(t) for t in task['command'])}")
        sys.exit(0)

    # Run preprocessing
    print(f"\n[3/4] Running preprocessing (parallel jobs: {args.jobs})...")
    success_count = 0
    fail_count = 0
    results = []

    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        futures = {executor.submit(run_preprocess, task, args.verbose): task
                   for task in tasks}

        for i, future in enumerate(as_completed(futures), 1):
            source_file, success, message = future.result()

            if success:
                success_count += 1
                status = "✓"
                if args.verbose:
                    print(f"  [{i}/{len(tasks)}] {status} {os.path.basename(source_file)}")
                    print(f"          -> {message}")
            else:
                fail_count += 1
                status = "✗"
                print(f"  [{i}/{len(tasks)}] {status} {os.path.basename(source_file)}")
                print(f"          Error: {message[:200]}")

            results.append({
                'source': source_file,
                'success': success,
                'output': message if success else None,
                'error': message if not success else None
            })

    # Summary
    print(f"\n[4/4] Done!")
    print(f"      Success: {success_count}")
    print(f"      Failed: {fail_count}")
    print(f"      Output location: {output_dir}")

    # Save results as JSON
    result_json_path = os.path.join(output_dir, '_preprocess_results.json')
    with open(result_json_path, 'w', encoding='utf-8') as f:
        json.dump({
            'summary': {
                'total': len(tasks),
                'success': success_count,
                'failed': fail_count
            },
            'files': results
        }, f, indent=2, ensure_ascii=False)
    print(f"      Result log: {result_json_path}")

    if fail_count > 0:
        sys.exit(1)


if __name__ == '__main__':
    main()
