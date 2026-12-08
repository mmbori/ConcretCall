#!/usr/bin/env python3
# utf-8

"""
Unified Function Pointer Analyzer for Preprocessed C Files (.i)

This tool performs comprehensive function pointer analysis on preprocessed C source
files (.i extension). Preprocessed files have all conditional compilation directives
(#ifdef, #ifndef, etc.) already evaluated, ensuring analysis covers only the code
that will actually be compiled.

Analysis Pipeline:
  Phase 1: PFP (Parameter Function Pointer) Analysis
    1-1. Scan function declarations for function pointer parameters
    1-2. Collect assigned functions from call sites
    1-3. Resolve recursive fp_name references

  Phase 2: SFP (Struct Function Pointer) Analysis
    2-1. Parse struct definitions containing function pointers
    2-2. Extract assignments from struct initializations and named assignments
    2-3. Resolve recursive references (SFP internal + PFP cross-references)

Usage:
  python3 fp_analyzer.py --source-dir /path/to/preprocessed [options]

Output Files:
  - pfp_resolved.json: Function pointer parameters with resolved assignments
  - sfp_resolved.json: Struct function pointers with resolved assignments
  - all_assigned_functions.txt: Combined list of all assigned function names

Author: [Your Name]
Date: 2025
"""

import argparse
import json
import os
import re
import sys
from collections import defaultdict, OrderedDict
from pathlib import Path
from typing import Dict, List, Set, Tuple, Optional


# ==============================================================================
# Constants
# ==============================================================================

C_KEYWORDS = {
    'if', 'else', 'elif', 'endif', 'ifdef', 'ifndef', 'defined',
    'for', 'while', 'do', 'switch', 'case', 'default', 'break', 'continue',
    'return', 'goto',
    'void', 'char', 'short', 'int', 'long', 'float', 'double',
    'signed', 'unsigned', 'const', 'volatile', 'restrict',
    'static', 'extern', 'auto', 'register', 'inline',
    'struct', 'union', 'enum', 'typedef',
    'sizeof', 'typeof', '__typeof__',
    '_Bool', '_Complex', '_Imaginary',
    'define', 'undef', 'include', 'pragma',
    'error', 'warning', 'line',
}

CTRL_KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof", "catch"}

TYPE_KEYWORDS = {
    "static", "inline", "extern", "register", "typedef",
    "const", "volatile", "restrict",
    "void", "char", "short", "int", "long",
    "signed", "unsigned", "float", "double",
    "size_t", "struct", "union", "enum",
    "_Atomic", "_Noreturn",
}

IDENT = r"[A-Za-z_]\w*"
RE_FUNC_PTR_NAME = re.compile(r"\(\s*\*\s*(?P<n>" + IDENT + r")\s*\)\s*\(")
CALL_NAME_RE = re.compile(r"\b(?P<n>" + IDENT + r")\s*\(")


# ==============================================================================
# Utility Functions
# ==============================================================================

def iter_preprocessed_files(source_dir: str):
    """Iterate over preprocessed (.i) files in the source directory."""
    for dirpath, _, filenames in os.walk(source_dir):
        for fn in filenames:
            if fn.endswith(".i"):
                yield os.path.join(dirpath, fn)


def is_identifier(tok: str) -> bool:
    """Check if token is a valid C identifier."""
    if not tok:
        return False
    if not (tok[0].isalpha() or tok[0] == '_'):
        return False
    return all(c.isalnum() or c == '_' for c in tok)


def normalize_token(tok: str) -> str:
    """Normalize a token (identifier, 0, or NULL)."""
    tok = tok.strip()
    if tok in ('0', 'NULL'):
        return tok
    if is_identifier(tok):
        return tok
    return ""


def is_valid_function_name(name: str) -> bool:
    """Validate if name is a valid function name (including 0 and NULL)."""
    if not name:
        return False
    if name in ('0', 'NULL'):
        return True
    if name.lower() in C_KEYWORDS:
        return False
    if not name.isidentifier():
        return False
    return True


def normalize_whitespace(text: str) -> str:
    """Normalize multi-line declarations to single line."""
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


def remove_comments(content: str) -> str:
    """Remove C/C++ style comments."""
    content = re.sub(r'//.*?\n', '\n', content)
    content = re.sub(r'/\*.*?\*/', '', content, flags=re.DOTALL)
    return content


def strip_comments_strings_and_directives(code: str, preserve_strings: bool = False) -> str:
    """
    Remove comments, strings, and preprocessor directives.
    
    Args:
        code: Source code
        preserve_strings: If True, preserve strings as placeholders for argument counting
    """
    res, i, n = [], 0, len(code)
    
    while i < n:
        c = code[i]
        
        # Preprocessor directive
        if c == '#':
            j = i + 1
            while j < n:
                if code[j] == '\\' and j + 1 < n and code[j + 1] == '\n':
                    j += 2
                    continue
                if code[j] == '\n':
                    j += 1
                    break
                j += 1
            res.append(' ')
            i = j
            continue
        
        # Single-line comment //
        if c == '/' and i + 1 < n and code[i + 1] == '/':
            j = i + 2
            while j < n and code[j] != '\n':
                j += 1
            res.append(' ')
            i = j
            
        # Block comment /* */
        elif c == '/' and i + 1 < n and code[i + 1] == '*':
            j = i + 2
            while j + 1 < n and not (code[j] == '*' and code[j + 1] == '/'):
                j += 1
            i = min(j + 2, n)
            res.append(' ')
            
        # String literal "..."
        elif c == '"':
            if preserve_strings:
                res.append('"__STR__"')
            else:
                res.append(' ')
            i += 1
            esc = False
            while i < n:
                if not esc and code[i] == '"':
                    i += 1
                    break
                esc = (not esc and code[i] == '\\')
                i += 1
                
        # Character literal '...'
        elif c == "'":
            if preserve_strings:
                res.append("'_'")
            else:
                res.append(' ')
            i += 1
            esc = False
            while i < n:
                if not esc and code[i] == "'":
                    i += 1
                    break
                esc = (not esc and code[i] == '\\')
                i += 1
        else:
            res.append(c)
            i += 1
            
    return ''.join(res)


def find_matching_paren(s: str, open_idx: int) -> int:
    """Find the closing parenthesis matching the one at open_idx."""
    if open_idx >= len(s) or s[open_idx] != '(':
        return -1
    
    depth = 0
    for i in range(open_idx, len(s)):
        if s[i] == '(':
            depth += 1
        elif s[i] == ')':
            depth -= 1
            if depth == 0:
                return i
    return -1


def find_matching_brace(content: str, start_pos: int) -> int:
    """Find the closing brace matching the one at start_pos."""
    if start_pos >= len(content) or content[start_pos] != '{':
        return -1
    
    depth = 1
    pos = start_pos + 1
    
    while pos < len(content) and depth > 0:
        if content[pos] == '{':
            depth += 1
        elif content[pos] == '}':
            depth -= 1
        pos += 1
    
    return pos - 1 if depth == 0 else -1


def last_identifier_before(s: str, pos: int) -> Optional[str]:
    """Extract identifier immediately before position."""
    j = pos - 1
    while j >= 0 and s[j].isspace():
        j -= 1
    end = j + 1
    while j >= 0 and (s[j].isalnum() or s[j] == '_'):
        j -= 1
    start = j + 1
    if start < end:
        name = s[start:end]
        if name and name not in CTRL_KEYWORDS:
            return name
    return None


def split_params(params: str) -> List[str]:
    """Split parameter string into individual parameters (handles nested parentheses)."""
    parts, buf, depth = [], [], 0
    for ch in params:
        if ch == '(':
            depth += 1
            buf.append(ch)
        elif ch == ')':
            depth = max(depth - 1, 0)
            buf.append(ch)
        elif ch == ',' and depth == 0:
            parts.append(''.join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append(''.join(buf).strip())
    return [p for p in parts if p]


def skip_ws_forward(s: str, i: int) -> int:
    """Skip whitespace forward."""
    while i < len(s) and s[i].isspace():
        i += 1
    return i


def skip_ws_backward(s: str, i: int) -> int:
    """Skip whitespace backward."""
    while i >= 0 and s[i].isspace():
        i -= 1
    return i


# ==============================================================================
# PFP Analysis (Parameter Function Pointers)
# ==============================================================================

def is_valid_function_pointer_param(param: str) -> bool:
    """
    Validate if parameter is a true function pointer.
    Excludes double pointers (**ptr).
    """
    m = RE_FUNC_PTR_NAME.search(param)
    if not m:
        return False
    
    ptr_start = param.find('(*')
    if ptr_start > 0:
        before = param[:ptr_start].rstrip()
        if before.endswith('*'):
            return False
    
    return True


def looks_like_function_decl_or_def(header: str) -> bool:
    """Check if header looks like a function declaration or definition."""
    p = header.find('(')
    if p == -1:
        return False
    q = find_matching_paren(header, p)
    if q == -1:
        return False
    fname = last_identifier_before(header, p)
    if not fname:
        return False
    tail = header[q + 1:].strip()
    return tail.startswith(';') or tail.startswith('{')


def iter_function_headers(clean_code: str):
    """Iterate over function declaration/definition headers."""
    i, n = 0, len(clean_code)
    while i < n:
        p = clean_code.find('(', i)
        if p == -1:
            break
        start = clean_code.rfind('\n', 0, p)
        start = 0 if start < 0 else start + 1
        q = find_matching_paren(clean_code, p)
        if q == -1:
            i = p + 1
            continue
        j = q + 1
        while j < n and clean_code[j].isspace():
            j += 1
        if j < n and clean_code[j] in [';', '{']:
            header = clean_code[start:j + 1]
            if looks_like_function_decl_or_def(header):
                yield header
            i = j + 1
        else:
            i = q + 1


def extract_fn_name_and_params(header: str) -> Tuple[Optional[str], Optional[str]]:
    """Extract function name and parameters from header."""
    p = header.find('(')
    if p == -1:
        return None, None
    q = find_matching_paren(header, p)
    if q == -1:
        return None, None
    fname = last_identifier_before(header, p)
    params = header[p + 1:q]
    return fname, params


def get_original_function_declaration(code: str, fn_name: str, fp_name: str) -> Optional[str]:
    """Find original function declaration in source code."""
    pattern = rf'\b{re.escape(fn_name)}\s*\('
    
    for match in re.finditer(pattern, code):
        start_pos = match.start()
        line_start = code.rfind('\n', max(0, start_pos - 500), start_pos)
        if line_start == -1:
            line_start = 0
        else:
            line_start += 1
        
        paren_start = match.start() + len(fn_name)
        while paren_start < len(code) and code[paren_start] != '(':
            paren_start += 1
        
        if paren_start >= len(code):
            continue
            
        paren_end = find_matching_paren(code, paren_start)
        if paren_end == -1:
            continue
        
        end_pos = paren_end + 1
        while end_pos < len(code) and code[end_pos].isspace():
            end_pos += 1
        
        if end_pos < len(code) and code[end_pos] in [';', '{']:
            decl = code[line_start:end_pos + 1]
            if fp_name in decl and '(*' in decl:
                return decl.strip()
    
    return None


def pfp_scan_function_pointer_params(source_dir: str, verbose: bool = False) -> OrderedDict:
    """
    PFP Phase 1: Scan function pointer parameters.
    
    Returns:
        OrderedDict: (fn_name, fp_name) -> {fp_sequence, assigned_fn, declaration, file_path}
    """
    acc: OrderedDict[Tuple[str, str], dict] = OrderedDict()
    
    for path in iter_preprocessed_files(source_dir):
        try:
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                original_code = f.read()
        except Exception:
            continue
            
        clean = strip_comments_strings_and_directives(original_code)
        
        for header in iter_function_headers(clean):
            fn_name, params = extract_fn_name_and_params(header)
            if not fn_name or not params:
                continue
                
            for idx, param in enumerate(split_params(params), start=1):
                if not is_valid_function_pointer_param(param):
                    continue
                    
                m = RE_FUNC_PTR_NAME.search(param)
                if not m:
                    continue
                    
                fp_name = m.group("n")
                key = (fn_name, fp_name)
                
                if key not in acc:
                    original_decl = get_original_function_declaration(
                        original_code, fn_name, fp_name
                    )
                    
                    acc[key] = {
                        "fp_sequence": idx,
                        "assigned_fn": set(),
                        "declaration": original_decl,
                        "file_path": os.path.basename(path),
                    }
                else:
                    if idx < acc[key]["fp_sequence"]:
                        acc[key]["fp_sequence"] = idx
    
    if verbose:
        print(f"  Found {len(acc)} function pointer parameters")
    
    return acc


def get_token_before(s: str, pos: int) -> Tuple[str, int]:
    """Get last identifier before position."""
    i = skip_ws_backward(s, pos - 1)
    if i < 0:
        return ("", -1)
    
    j = i
    while j >= 0 and (s[j].isalnum() or s[j] == '_'):
        j -= 1
    
    token = s[j + 1:i + 1]
    return (token, j + 1) if token else ("", -1)


def is_function_call(code: str, name_start: int, open_paren: int, close_paren: int) -> bool:
    """Determine if func(...) is actually a function call."""
    # Check after
    j = skip_ws_forward(code, close_paren + 1)
    if j < len(code):
        ch = code[j]
        if ch == '{':
            return False
    
    # Check before
    token, token_pos = get_token_before(code, name_start)
    
    if token == "return":
        return True
    
    if token in TYPE_KEYWORDS:
        return False
    
    i = skip_ws_backward(code, name_start - 1)
    if i < 0:
        return True
    
    prev_char = code[i]
    
    if prev_char in '=,()?:!~+-*/%&|^<>[{':
        return True
    
    if prev_char == '*':
        k = skip_ws_backward(code, i - 1)
        if k >= 0 and code[k] == '(':
            return False
        return True
    
    if prev_char == ')':
        return True
    
    if prev_char.isalnum() or prev_char == '_':
        if token in TYPE_KEYWORDS:
            return False
        return False
    
    return True


def find_function_calls(code: str, fn_name: str) -> List[Tuple[int, str]]:
    """Find call sites of fn_name in code."""
    results = []
    pattern = re.compile(rf'\b{re.escape(fn_name)}\s*\(')
    
    for m in pattern.finditer(code):
        name_start = m.start()
        open_paren = m.end() - 1
        
        close_paren = find_matching_paren(code, open_paren)
        if close_paren == -1:
            continue
        
        if is_function_call(code, name_start, open_paren, close_paren):
            args_str = code[open_paren + 1:close_paren]
            results.append((name_start, args_str))
    
    return results


def split_arguments(args_str: str) -> List[str]:
    """Split function call arguments."""
    args, current, depth = [], [], 0
    
    for ch in args_str:
        if ch == '(':
            depth += 1
            current.append(ch)
        elif ch == ')':
            depth -= 1
            current.append(ch)
        elif ch == ',' and depth == 0:
            args.append(''.join(current).strip())
            current = []
        else:
            current.append(ch)
    
    if current:
        args.append(''.join(current).strip())
    
    return [a for a in args if a]


def normalize_argument(arg: str) -> Optional[str]:
    """
    Extract function name from argument.
    - "&myFunc" → "myFunc"
    - "0", "0L" → "0"
    - "NULL" → "NULL"
    """
    s = arg.strip()
    
    if not s:
        return None
    
    # Numeric literal
    if re.match(r'^0+[uUlL]*$', s, re.IGNORECASE):
        return '0'
    
    # NULL
    if s in ('NULL', 'nullptr', 'null'):
        return 'NULL'
    
    # Remove &
    if s.startswith('&'):
        s = s[1:].strip()
    
    # Remove casts
    while True:
        s_stripped = s.strip()
        if s_stripped.startswith('('):
            close = find_matching_paren(s_stripped, 0)
            if close > 0 and close < len(s_stripped) - 1:
                inner = s_stripped[1:close]
                if not any(op in inner for op in '=+-*/%&|^<>[]{}'):
                    s = s_stripped[close + 1:].strip()
                    continue
        break
    
    # Remove surrounding parentheses
    while s.startswith('(') and s.endswith(')'):
        inner_close = find_matching_paren(s, 0)
        if inner_close == len(s) - 1:
            s = s[1:-1].strip()
        else:
            break
    
    # Extract last identifier
    match = re.search(r'[A-Za-z_]\w*$', s)
    if match:
        return match.group(0)
    
    return None


def pfp_fill_assigned_functions(
    acc: OrderedDict,
    source_dir: str,
    verbose: bool = False
) -> None:
    """
    PFP Phase 2: Collect assigned functions from call sites.
    
    Args:
        acc: Function pointer map from Phase 1 (modified in-place)
        source_dir: Source directory
    """
    target_functions = {fn_name for fn_name, _ in acc.keys()}
    
    fn_to_fps: Dict[str, List[Tuple[str, int]]] = defaultdict(list)
    for (fn_name, fp_name), v in acc.items():
        fn_to_fps[fn_name].append((fp_name, v["fp_sequence"]))
    
    assigned: Dict[Tuple[str, str, int], Set[str]] = {}
    
    file_count = 0
    for path in iter_preprocessed_files(source_dir):
        try:
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                code = f.read()
        except Exception:
            continue
        
        file_count += 1
        clean_code = strip_comments_strings_and_directives(code, preserve_strings=True)
        
        for fn_name in target_functions:
            callsites = find_function_calls(clean_code, fn_name)
            
            if not callsites:
                continue
            
            fps = fn_to_fps[fn_name]
            
            for _, args_str in callsites:
                args = split_arguments(args_str)
                
                for fp_name, fp_seq in fps:
                    arg_idx = fp_seq - 1
                    
                    if arg_idx < 0 or arg_idx >= len(args):
                        continue
                    
                    normalized = normalize_argument(args[arg_idx])
                    
                    if normalized:
                        key = (fn_name, fp_name, fp_seq)
                        assigned.setdefault(key, set()).add(normalized)
    
    for (fn_name, fp_name), v in acc.items():
        key = (fn_name, fp_name, v["fp_sequence"])
        if key in assigned:
            v["assigned_fn"].update(assigned[key])
    
    if verbose:
        filled = sum(1 for v in acc.values() if v["assigned_fn"])
        print(f"  Scanned {file_count} files")
        print(f"  Filled {filled}/{len(acc)} entries")


def pfp_resolve_fp_recursive(
    fp_name: str,
    fp_map: Dict[str, Set[str]],
    all_fp_names: Set[str],
    cache: Dict[str, Set[str]],
    visiting: Set[str]
) -> Set[str]:
    """Recursively expand fp_name's assigned_fn."""
    if fp_name in cache:
        return cache[fp_name]
    
    if fp_name in visiting:
        cache[fp_name] = set()
        return set()
    
    visiting.add(fp_name)
    
    result: Set[str] = set()
    assigned = fp_map.get(fp_name, set())
    
    for tok in assigned:
        if tok in all_fp_names:
            expanded = pfp_resolve_fp_recursive(tok, fp_map, all_fp_names, cache, visiting)
            result.update(expanded)
        else:
            result.add(tok)
    
    visiting.remove(fp_name)
    cache[fp_name] = result
    return result


def pfp_expand_references(records: List[Dict], verbose: bool = False) -> List[Dict]:
    """
    PFP Phase 3: Expand recursive references.
    
    Args:
        records: Records from Phase 2
    
    Returns:
        Expanded records
    """
    all_fp_names: Set[str] = {rec["fp_name"] for rec in records if rec.get("fp_name")}
    
    fp_map: Dict[str, Set[str]] = {}
    for rec in records:
        fp_name = rec.get("fp_name", "")
        if not fp_name:
            continue
        
        for tok in rec.get("assigned_fn", []):
            normalized = normalize_token(tok)
            if normalized:
                fp_map.setdefault(fp_name, set()).add(normalized)
    
    cache: Dict[str, Set[str]] = {}
    expanded_map: Dict[str, List[str]] = {}
    
    for fp_name, assigned in fp_map.items():
        result_set: Set[str] = set()
        
        for tok in assigned:
            if tok in all_fp_names:
                expanded_tokens = pfp_resolve_fp_recursive(tok, fp_map, all_fp_names, cache, set())
                result_set.update(expanded_tokens)
            else:
                result_set.add(tok)
        
        expanded_map[fp_name] = sorted(result_set)
    
    expanded_records: List[Dict] = []
    
    for rec in records:
        new_rec = dict(rec)
        result_set: Set[str] = set()
        
        for tok in rec.get("assigned_fn", []):
            normalized = normalize_token(tok)
            if not normalized:
                continue
            
            if normalized in all_fp_names and normalized in expanded_map:
                result_set.update(expanded_map[normalized])
            else:
                result_set.add(normalized)
        
        new_rec["assigned_fn"] = sorted(result_set)
        expanded_records.append(new_rec)
    
    if verbose:
        original_count = sum(len(rec.get("assigned_fn", [])) for rec in records)
        expanded_count = sum(len(rec.get("assigned_fn", [])) for rec in expanded_records)
        print(f"  Original count: {original_count}")
        print(f"  Expanded count: {expanded_count}")
    
    return expanded_records


def analyze_pfp(source_dir: str, output_path: str, verbose: bool = False) -> Tuple[Set[str], Dict[str, Set[str]]]:
    """
    Complete PFP analysis pipeline.
    
    Args:
        source_dir: Source directory
        output_path: Output JSON path
        verbose: Enable verbose output
    
    Returns:
        (pfp_fp_names, pfp_map): Set of fp_names and fp_name -> assigned_fn mapping
    """
    print("=" * 70)
    print("PFP Analysis: Parameter Function Pointers")
    print("=" * 70)
    
    # Phase 1: Scan
    print("\n[PFP Phase 1] Scanning function pointer parameters...")
    acc = pfp_scan_function_pointer_params(source_dir, verbose=verbose)
    
    if not acc:
        print("  ⚠️  No function pointer parameters found")
        return set(), {}
    
    print(f"  ✓ Found {len(acc)} function pointer parameters")
    
    # Phase 2: Fill
    print("\n[PFP Phase 2] Collecting assigned functions from call sites...")
    pfp_fill_assigned_functions(acc, source_dir, verbose=verbose)
    
    filled_count = sum(1 for v in acc.values() if v["assigned_fn"])
    print(f"  ✓ Filled {filled_count}/{len(acc)} entries")
    
    # Convert to records
    intermediate_records: List[Dict] = []
    for (fn_name, fp_name), v in acc.items():
        entry = {
            "fn_name": fn_name,
            "fp_name": fp_name,
            "fp_sequence": v["fp_sequence"],
            "assigned_fn": sorted(v["assigned_fn"]),
        }
        
        if v.get("declaration"):
            decl_lines = v["declaration"].split('\n')
            entry["line"] = [line.strip() for line in decl_lines if line.strip()]
        
        if v.get("file_path"):
            entry["file"] = v["file_path"]
            
        intermediate_records.append(entry)
    
    intermediate_records.sort(key=lambda r: (r["fn_name"], r["fp_sequence"], r["fp_name"]))
    
    # Phase 3: Expand
    print("\n[PFP Phase 3] Expanding recursive references...")
    final_records = pfp_expand_references(intermediate_records, verbose=verbose)
    
    # Statistics
    print("\n[PFP Statistics]")
    total = len(final_records)
    filled = sum(1 for rec in final_records if rec["assigned_fn"])
    total_assigned = sum(len(rec["assigned_fn"]) for rec in final_records)
    
    print(f"  Total entries: {total}")
    print(f"  Entries with assigned_fn: {filled} ({filled/max(total,1)*100:.1f}%)")
    print(f"  Total assigned functions: {total_assigned}")
    
    # Save
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(final_records, f, indent=2, ensure_ascii=False)
    
    print(f"\n  ✓ Saved to: {output_path}")
    
    # Build return maps
    pfp_fp_names: Set[str] = set()
    pfp_map: Dict[str, Set[str]] = {}
    
    for rec in final_records:
        fp_name = rec.get("fp_name", "")
        assigned_fn = rec.get("assigned_fn", [])
        
        if fp_name:
            pfp_fp_names.add(fp_name)
            if fp_name in pfp_map:
                pfp_map[fp_name].update(assigned_fn)
            else:
                pfp_map[fp_name] = set(assigned_fn)
    
    return pfp_fp_names, pfp_map


# ==============================================================================
# SFP Analysis (Struct Function Pointers)
# ==============================================================================

def find_separate_typedefs(source_dir: str, verbose: bool = False) -> Dict[str, Set[str]]:
    """
    Find separate typedef statements.
    Pattern: typedef struct struct_name alias_name;
    """
    typedef_map = defaultdict(set)
    typedef_pattern = re.compile(
        r'typedef\s+struct\s+(\w+)\s+\*?(\w+)\s*;',
        re.MULTILINE
    )
    
    for file_path in iter_preprocessed_files(source_dir):
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
            
            content_clean = remove_comments(content)
            
            for match in typedef_pattern.finditer(content_clean):
                struct_name = match.group(1)
                alias_name = match.group(2)
                
                if alias_name and alias_name.isidentifier() and alias_name.lower() not in C_KEYWORDS:
                    typedef_map[struct_name].add(alias_name)
                    if verbose:
                        print(f"  [TYPEDEF] struct {struct_name} -> {alias_name}")
        except Exception:
            pass
    
    return dict(typedef_map)


def extract_all_struct_names(struct_content: str) -> List[str]:
    """Extract all names (aliases) of a struct."""
    names = []
    
    # Tag name
    tag_pattern = re.compile(r'\b(?:struct|union)\s+(\w+)\s*\{')
    tag_match = tag_pattern.search(struct_content)
    if tag_match:
        names.append(tag_match.group(1))
    
    # Typedef aliases
    typedef_pattern = re.compile(r'\}\s*([^;]+);', re.DOTALL)
    typedef_match = typedef_pattern.search(struct_content)
    
    if typedef_match and struct_content.strip().startswith('typedef'):
        aliases_str = typedef_match.group(1)
        for alias in aliases_str.split(','):
            alias = alias.strip()
            alias = re.sub(r'\*+', '', alias).strip()
            alias = re.sub(r'\[.*?\]', '', alias).strip()
            if alias and alias.isidentifier() and alias.lower() not in C_KEYWORDS:
                names.append(alias)
    
    return list(set(names))


def find_struct_boundaries(content: str) -> List[Tuple[int, int]]:
    """Find struct boundaries in source file."""
    boundaries = []
    pattern = re.compile(r'\b(?:typedef\s+)?(?:struct|union)(?:\s+\w+)?\s*\{', re.MULTILINE)
    
    for match in pattern.finditer(content):
        start_pos = match.start()
        brace_pos = match.end() - 1
        
        brace_count = 1
        pos = brace_pos + 1
        
        while pos < len(content) and brace_count > 0:
            if content[pos] == '{':
                brace_count += 1
            elif content[pos] == '}':
                brace_count -= 1
            pos += 1
        
        if brace_count == 0:
            while pos < len(content) and content[pos] not in ';\n':
                pos += 1
            if pos < len(content):
                pos += 1
            boundaries.append((start_pos, pos))
    
    return boundaries


def extract_function_pointer_pattern(decl: str) -> Optional[Tuple[str, str]]:
    """Extract function pointer pattern from declaration."""
    decl = normalize_whitespace(decl)
    
    ptr_pattern = re.search(r'\(\s*\*\s*(\w+)\s*\)', decl)
    if not ptr_pattern:
        return None
    
    fp_name = ptr_pattern.group(1)
    
    after_ptr = decl[ptr_pattern.end():].strip()
    if not after_ptr.startswith('('):
        return None
    
    start_pos = ptr_pattern.end()
    while start_pos < len(decl) and decl[start_pos].isspace():
        start_pos += 1
    
    if start_pos >= len(decl) or decl[start_pos] != '(':
        return None
    
    depth = 1
    pos = start_pos + 1
    
    while pos < len(decl) and depth > 0:
        if decl[pos] == '(':
            depth += 1
        elif decl[pos] == ')':
            depth -= 1
        pos += 1
    
    if depth != 0:
        return None
    
    return_type = decl[:ptr_pattern.start()].strip()
    return_type = re.sub(r'\b(const|volatile|static|extern|inline)\b', '', return_type).strip()
    
    return (return_type, fp_name)


def find_function_pointers_with_index(struct_content: str, verbose: bool = False) -> List[Tuple[str, str, str, int]]:
    """Find function pointers with their indices in struct content."""
    function_pointers = []
    
    brace_start = struct_content.find('{')
    brace_end = struct_content.rfind('}')
    if brace_start == -1 or brace_end == -1:
        return function_pointers
    
    body = struct_content[brace_start+1:brace_end]
    body = remove_comments(body)
    
    # Split declarations
    declarations = []
    current_decl = []
    depth = 0
    
    for char in body + ';':
        if char == '(':
            depth += 1
            current_decl.append(char)
        elif char == ')':
            depth -= 1
            current_decl.append(char)
        elif char == ';' and depth == 0:
            decl = ''.join(current_decl).strip()
            if decl:
                declarations.append(decl)
            current_decl = []
        else:
            current_decl.append(char)
    
    member_index = 0
    
    for decl in declarations:
        decl_normalized = normalize_whitespace(decl)
        
        if not decl_normalized or decl_normalized.startswith('#'):
            continue
        if '{' in decl_normalized or '}' in decl_normalized:
            continue
        if re.search(r':\s*\d+\s*$', decl_normalized):
            member_index += 1
            continue
        
        result = extract_function_pointer_pattern(decl_normalized)
        if result:
            return_type, fp_name = result
            if fp_name and len(fp_name) > 1 and fp_name.isidentifier():
                fp_info = (return_type, fp_name, "", member_index)
                if not any(existing[1] == fp_info[1] for existing in function_pointers):
                    function_pointers.append(fp_info)
                    if verbose:
                        print(f"    [FP] {return_type} (*{fp_name})(...) (index={member_index})")
        
        member_index += 1
    
    return function_pointers


def find_struct_with_function_pointers(
    source_dir: str,
    separate_typedefs: Dict[str, Set[str]],
    verbose: bool = False
) -> Dict[str, Tuple[List[str], List[Tuple[str, str, str, int]]]]:
    """Find structs containing function pointers."""
    struct_info = {}
    
    for file_path in iter_preprocessed_files(source_dir):
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
        except Exception:
            continue
        
        boundaries = find_struct_boundaries(content)
        
        for start, end in boundaries:
            struct_content = content[start:end]
            fps = find_function_pointers_with_index(struct_content, verbose)
            
            if fps:
                aliases = extract_all_struct_names(struct_content)
                
                if aliases:
                    primary_name = aliases[0]
                    
                    # Add aliases from separate typedefs
                    if primary_name in separate_typedefs:
                        for typedef_alias in separate_typedefs[primary_name]:
                            if typedef_alias not in aliases:
                                aliases.append(typedef_alias)
                    
                    # Auto-add _t suffix for _s structs
                    if primary_name.endswith('_s'):
                        t_alias = primary_name[:-2] + '_t'
                        if t_alias not in aliases:
                            aliases.append(t_alias)
                    
                    if primary_name not in struct_info:
                        struct_info[primary_name] = (aliases, fps)
                        if verbose:
                            print(f"  [STRUCT] {primary_name}: {len(fps)} fps, aliases: {aliases}")
                    else:
                        existing_aliases, existing_fps = struct_info[primary_name]
                        merged_aliases = list(set(existing_aliases + aliases))
                        merged_fps = existing_fps[:]
                        for new_fp in fps:
                            if not any(existing[1] == new_fp[1] for existing in merged_fps):
                                merged_fps.append(new_fp)
                        struct_info[primary_name] = (merged_aliases, merged_fps)
    
    return struct_info


def find_struct_initializations(
    source_dir: str,
    struct_info_map: Dict[str, Tuple[List[str], List[Tuple[str, str, str, int]]]],
    verbose: bool = False
) -> Dict[str, Set[str]]:
    """Find function pointer assignments from struct initializations."""
    
    # Build index/name maps
    struct_fp_index_map = {}
    struct_fp_name_map = {}
    
    for primary_name, (aliases, fps) in struct_info_map.items():
        for alias in aliases:
            idx_map = {}
            name_map = {}
            for return_type, fp_name, type_info, idx in fps:
                idx_map[idx] = fp_name
                name_map[fp_name] = fp_name
            struct_fp_index_map[alias] = idx_map
            struct_fp_name_map[alias] = name_map
    
    fp_assignments = defaultdict(set)
    
    for file_path in iter_preprocessed_files(source_dir):
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
            
            content_clean = remove_comments(content)
            
            for struct_name in struct_fp_index_map.keys():
                # Initialization pattern with const, static, extern, struct keywords
                init_pattern = re.compile(
                    rf'(?:const\s+|static\s+|extern\s+|struct\s+)*\b{re.escape(struct_name)}\s+(\w+)\s*=\s*\{{',
                    re.MULTILINE
                )
                
                for match in init_pattern.finditer(content_clean):
                    brace_start = match.end() - 1
                    brace_end = find_matching_brace(content_clean, brace_start)
                    if brace_end == -1:
                        continue
                    
                    init_content = content_clean[brace_start+1:brace_end]
                    is_designated = bool(re.search(r'\.\w+\s*=', init_content))
                    
                    if is_designated:
                        # Designated initializer
                        fp_name_map = struct_fp_name_map[struct_name]
                        designated_pattern = re.compile(r'\.(\w+)\s*=\s*([^,}]+)')
                        
                        for des_match in designated_pattern.finditer(init_content):
                            field_name = des_match.group(1)
                            value = des_match.group(2).strip()
                            
                            if field_name in fp_name_map:
                                fp_name = fp_name_map[field_name]
                                func_match = re.match(r'^\s*&?(\w+)\s*$', value)
                                if func_match:
                                    func_name = func_match.group(1)
                                    if is_valid_function_name(func_name):
                                        fp_assignments[fp_name].add(func_name)
                                        if verbose:
                                            print(f"    [INIT-DES] {struct_name}.{fp_name} = {func_name}")
                    else:
                        # Positional initializer
                        values = []
                        depth = 0
                        current_value = []
                        
                        for char in init_content:
                            if char in '({[':
                                depth += 1
                                current_value.append(char)
                            elif char in ')}]':
                                depth -= 1
                                current_value.append(char)
                            elif char == ',' and depth == 0:
                                val = ''.join(current_value).strip()
                                values.append(val if val else "0")
                                current_value = []
                            else:
                                current_value.append(char)
                        
                        val = ''.join(current_value).strip()
                        if val:
                            values.append(val)
                        
                        fp_index_map = struct_fp_index_map[struct_name]
                        
                        for idx, value in enumerate(values):
                            if idx in fp_index_map:
                                fp_name = fp_index_map[idx]
                                func_match = re.match(r'^\s*&?(\w+)\s*$', value.strip())
                                if func_match:
                                    func_name = func_match.group(1)
                                    if is_valid_function_name(func_name):
                                        fp_assignments[fp_name].add(func_name)
                                        if verbose:
                                            print(f"    [INIT-IDX] {struct_name}.{fp_name}[{idx}] = {func_name}")
        except Exception:
            pass
    
    return dict(fp_assignments)


def find_named_assignments(
    source_dir: str,
    fp_names: Set[str],
    verbose: bool = False
) -> Dict[str, Set[str]]:
    """Find assignments via .fpName = and ->fpName = patterns."""
    fp_assignments = defaultdict(set)
    
    assignment_patterns = []
    for fp_name in fp_names:
        assignment_patterns.append((
            fp_name,
            re.compile(rf'\w+->{re.escape(fp_name)}\s*=\s*&?(\w+)\s*[;,]', re.MULTILINE)
        ))
        assignment_patterns.append((
            fp_name,
            re.compile(rf'\w+\.{re.escape(fp_name)}\s*=\s*&?(\w+)\s*[;,]', re.MULTILINE)
        ))
    
    for file_path in iter_preprocessed_files(source_dir):
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
            
            content_clean = remove_comments(content)
            
            for fp_name, pattern in assignment_patterns:
                for match in pattern.finditer(content_clean):
                    func_name = match.group(1)
                    if is_valid_function_name(func_name):
                        fp_assignments[fp_name].add(func_name)
                        if verbose:
                            print(f"    [ASSIGN] {fp_name} = {func_name}")
        except Exception:
            pass
    
    return dict(fp_assignments)


def sfp_resolve_fp_recursive(
    fp_name: str,
    current_func: str,
    sfp_map: Dict[str, List[str]],
    pfp_map: Dict[str, Set[str]],
    all_sfp_fp_names: Set[str],
    all_pfp_fp_names: Set[str],
    cache: Dict[str, Set[str]],
    visiting: Set[str]
) -> Set[str]:
    """
    Recursively expand a function reference.
    Handles both SFP internal references and PFP cross-references.
    """
    cache_key = current_func
    
    if cache_key in cache:
        return cache[cache_key]
    
    if cache_key in visiting:
        cache[cache_key] = set()
        return set()
    
    # PFP fp_name -> expand using PFP's assigned_fn
    if current_func in all_pfp_fp_names:
        visiting.add(cache_key)
        result: Set[str] = set()
        
        if current_func in pfp_map:
            for func in pfp_map[current_func]:
                normalized = normalize_token(func)
                if not normalized:
                    continue
                expanded = sfp_resolve_fp_recursive(
                    fp_name, func, sfp_map, pfp_map,
                    all_sfp_fp_names, all_pfp_fp_names, cache, visiting
                )
                result.update(expanded)
        
        visiting.remove(cache_key)
        cache[cache_key] = result
        return result
    
    # SFP fp_name -> expand using SFP's assigned_fn
    if current_func in all_sfp_fp_names:
        visiting.add(cache_key)
        result: Set[str] = set()
        
        if current_func in sfp_map:
            for func in sfp_map[current_func]:
                normalized = normalize_token(func)
                if not normalized:
                    continue
                expanded = sfp_resolve_fp_recursive(
                    fp_name, func, sfp_map, pfp_map,
                    all_sfp_fp_names, all_pfp_fp_names, cache, visiting
                )
                result.update(expanded)
        
        visiting.remove(cache_key)
        cache[cache_key] = result
        return result
    
    # Not an fp_name -> return as-is
    cache[cache_key] = {current_func}
    return {current_func}


def sfp_expand_record_with_pfp(
    record: Dict,
    sfp_map: Dict[str, List[str]],
    pfp_map: Dict[str, Set[str]],
    all_sfp_fp_names: Set[str],
    all_pfp_fp_names: Set[str],
    verbose: bool = False
) -> Dict:
    """Expand a single record's assigned_fn (including PFP references)."""
    fp_name = record.get("fp_name", "")
    assigned_fn = record.get("assigned_fn", [])
    
    result_set: Set[str] = set()
    cache: Dict[str, Set[str]] = {}
    
    for func in assigned_fn:
        normalized = normalize_token(func)
        if not normalized:
            continue
        
        expanded = sfp_resolve_fp_recursive(
            fp_name, normalized, sfp_map, pfp_map,
            all_sfp_fp_names, all_pfp_fp_names, cache, set()
        )
        
        if expanded:
            result_set.update(expanded)
            
            if verbose and normalized in all_pfp_fp_names and len(expanded) > 0:
                print(f"    [PFP] {fp_name}: {normalized} -> {sorted(expanded)}")
            elif verbose and normalized in all_sfp_fp_names and len(expanded) > 1:
                print(f"    [SFP] {fp_name}: {normalized} -> {sorted(expanded)}")
    
    new_record = dict(record)
    new_record["assigned_fn"] = sorted(result_set)
    return new_record


def sfp_resolve_fp_references_with_pfp(
    records: List[Dict],
    pfp_fp_names: Set[str],
    pfp_map: Dict[str, Set[str]],
    verbose: bool = False
) -> List[Dict]:
    """Resolve all fp references (SFP internal + PFP cross-references)."""
    
    # Collect all SFP fp_names
    all_sfp_fp_names: Set[str] = set()
    for rec in records:
        fp_name = rec.get("fp_name", "")
        if fp_name:
            all_sfp_fp_names.add(fp_name)
    
    # Build SFP fp_name -> assigned_fn map
    sfp_map: Dict[str, List[str]] = {}
    for rec in records:
        fp_name = rec.get("fp_name", "")
        if fp_name:
            assigned = rec.get("assigned_fn", [])
            if fp_name in sfp_map:
                sfp_map[fp_name] = list(set(sfp_map[fp_name] + assigned))
            else:
                sfp_map[fp_name] = assigned
    
    if verbose:
        print(f"  SFP fp_names: {len(all_sfp_fp_names)}")
        print(f"  PFP fp_names: {len(pfp_fp_names)}")
        
        pfp_refs = 0
        for rec in records:
            for func in rec.get("assigned_fn", []):
                if func in pfp_fp_names:
                    pfp_refs += 1
        print(f"  PFP references in SFP: {pfp_refs}")
    
    # Expand each record
    expanded_records = []
    expansion_count = 0
    pfp_expansion_count = 0
    
    for rec in records:
        original_funcs = set(rec.get("assigned_fn", []))
        has_pfp_ref = any(func in pfp_fp_names for func in original_funcs)
        
        expanded_rec = sfp_expand_record_with_pfp(
            rec, sfp_map, pfp_map,
            all_sfp_fp_names, pfp_fp_names, verbose
        )
        expanded_funcs = set(expanded_rec.get("assigned_fn", []))
        
        if original_funcs != expanded_funcs:
            expansion_count += 1
            if has_pfp_ref:
                pfp_expansion_count += 1
        
        expanded_records.append(expanded_rec)
    
    if verbose:
        print(f"  Total expanded: {expansion_count}")
        print(f"  PFP-expanded: {pfp_expansion_count}")
    
    return expanded_records


def aggregate_sfp_results(
    struct_info_map: Dict[str, Tuple[List[str], List[Tuple[str, str, str, int]]]],
    init_assignments: Dict[str, Set[str]],
    named_assignments: Dict[str, Set[str]]
) -> List[Dict]:
    """Aggregate SFP Phase 1-2 results."""
    fp_info_map = {}
    
    for primary_name, (aliases, fps) in struct_info_map.items():
        for return_type, fp_name, type_info, idx in fps:
            if fp_name not in fp_info_map:
                fp_info_map[fp_name] = {
                    "struct_name": primary_name,
                    "struct_aliases": aliases,
                    "fp_index": idx,
                    "return_type": return_type,
                    "assigned_fn": set()
                }
    
    for fp_name, funcs in init_assignments.items():
        if fp_name in fp_info_map:
            fp_info_map[fp_name]["assigned_fn"].update(funcs)
    
    for fp_name, funcs in named_assignments.items():
        if fp_name in fp_info_map:
            fp_info_map[fp_name]["assigned_fn"].update(funcs)
    
    result = []
    for fp_name, info in sorted(fp_info_map.items()):
        result.append({
            "fp_name": fp_name,
            "struct_name": info["struct_name"],
            "struct_aliases": info["struct_aliases"],
            "fp_index": info["fp_index"],
            "assigned_fn": sorted(info["assigned_fn"]),
        })
    
    return result


def analyze_sfp(
    source_dir: str,
    output_path: str,
    pfp_fp_names: Set[str],
    pfp_map: Dict[str, Set[str]],
    verbose: bool = False
) -> List[Dict]:
    """
    Complete SFP analysis pipeline.
    
    Args:
        source_dir: Source directory
        output_path: Output JSON path
        pfp_fp_names: PFP fp_names for cross-reference resolution
        pfp_map: PFP fp_name -> assigned_fn mapping
        verbose: Enable verbose output
    
    Returns:
        Final SFP records
    """
    print("\n" + "=" * 70)
    print("SFP Analysis: Struct Function Pointers")
    print("=" * 70)
    
    # Phase 1: Parse structs
    print("\n[SFP Phase 1] Parsing struct function pointers...")
    
    print("  Collecting separate typedefs...")
    separate_typedefs = find_separate_typedefs(source_dir, verbose)
    print(f"  Found {len(separate_typedefs)} separate typedef mappings")
    
    print("  Searching structs with function pointers...")
    struct_info_map = find_struct_with_function_pointers(source_dir, separate_typedefs, verbose)
    
    if not struct_info_map:
        print("  ⚠️  No structs with function pointers found")
        return []
    
    total_fps = sum(len(fps) for _, fps in struct_info_map.values())
    total_aliases = sum(len(aliases) for aliases, _ in struct_info_map.values())
    print(f"  ✓ Found {len(struct_info_map)} structs, {total_aliases} aliases, {total_fps} function pointers")
    
    # Phase 2: Analyze assignments
    print("\n[SFP Phase 2] Analyzing assignment patterns...")
    
    print("  Finding struct initializations...")
    init_assignments = find_struct_initializations(source_dir, struct_info_map, verbose)
    init_count = sum(len(v) for v in init_assignments.values())
    print(f"  ✓ Found {init_count} assignments from initializations")
    
    print("  Finding named assignments...")
    all_fp_names = set()
    for _, fps in struct_info_map.values():
        for _, fp_name, _, _ in fps:
            all_fp_names.add(fp_name)
    
    named_assignments = find_named_assignments(source_dir, all_fp_names, verbose)
    named_count = sum(len(v) for v in named_assignments.values())
    print(f"  ✓ Found {named_count} assignments from named patterns")
    
    # Aggregate intermediate results
    print("\n  Aggregating results...")
    intermediate_records = aggregate_sfp_results(struct_info_map, init_assignments, named_assignments)
    
    # Phase 3: Resolve references
    print("\n[SFP Phase 3] Resolving recursive references...")
    if pfp_fp_names:
        print("         (including PFP cross-references)")
    
    final_records = sfp_resolve_fp_references_with_pfp(
        intermediate_records, pfp_fp_names, pfp_map, verbose
    )
    
    # Statistics
    print("\n[SFP Statistics]")
    total = len(final_records)
    filled = sum(1 for rec in final_records if rec["assigned_fn"])
    total_assigned = sum(len(rec["assigned_fn"]) for rec in final_records)
    
    print(f"  Total function pointers: {total}")
    print(f"  With assigned functions: {filled} ({filled/max(total,1)*100:.1f}%)")
    print(f"  Total assigned functions: {total_assigned}")
    
    # PFP expansion statistics
    if pfp_fp_names:
        remaining_pfp_refs = 0
        for rec in final_records:
            for func in rec.get("assigned_fn", []):
                if func in pfp_fp_names:
                    remaining_pfp_refs += 1
        
        if remaining_pfp_refs > 0:
            print(f"  ⚠️  Remaining PFP references: {remaining_pfp_refs}")
        else:
            print(f"  ✓ All PFP references resolved")
    
    # Save
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(final_records, f, indent=2, ensure_ascii=False)
    
    print(f"\n  ✓ Saved to: {output_path}")
    
    return final_records


def extract_all_assigned_functions(
    sfp_records: List[Dict],
    pfp_map: Dict[str, Set[str]],
    pfp_fp_names: Set[str],
    sfp_fp_names: Set[str],
    output_path: str
) -> Set[str]:
    """
    Extract all unique assigned function names from SFP and PFP.
    
    Args:
        sfp_records: Final SFP records
        pfp_map: PFP fp_name -> assigned_fn mapping
        pfp_fp_names: Set of PFP fp_names
        sfp_fp_names: Set of SFP fp_names
        output_path: Output file path
    
    Returns:
        Set of all assigned function names
    """
    print("\n" + "=" * 70)
    print("Extracting All Assigned Functions")
    print("=" * 70)
    
    all_assigned_funcs: Set[str] = set()
    
    # Collect from SFP
    for rec in sfp_records:
        for func in rec.get("assigned_fn", []):
            if func and func not in ('0', 'NULL'):
                all_assigned_funcs.add(func)
    
    sfp_count = len(all_assigned_funcs)
    print(f"  SFP assigned functions: {sfp_count}")
    
    # Collect from PFP
    pfp_only_count = 0
    if pfp_map:
        for funcs in pfp_map.values():
            for func in funcs:
                if func and func not in ('0', 'NULL'):
                    if func not in all_assigned_funcs:
                        pfp_only_count += 1
                    all_assigned_funcs.add(func)
    
    print(f"  PFP additional functions: {pfp_only_count}")
    print(f"  Total unique functions: {len(all_assigned_funcs)}")
    
    # Exclude fp_names themselves
    all_fp_names_combined = sfp_fp_names | pfp_fp_names
    final_funcs = all_assigned_funcs - all_fp_names_combined
    removed_fps = len(all_assigned_funcs) - len(final_funcs)
    
    if removed_fps > 0:
        print(f"  Removed fp_name references: {removed_fps}")
    
    print(f"  Final unique functions: {len(final_funcs)}")
    
    # Save sorted list
    sorted_funcs = sorted(final_funcs)
    
    with open(output_path, 'w', encoding='utf-8') as f:
        for func in sorted_funcs:
            f.write(func + '\n')
    
    print(f"  ✓ Saved to: {output_path}")
    
    return final_funcs


# ==============================================================================
# Main Entry Point
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Unified Function Pointer Analyzer for Preprocessed C Files (.i)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Analysis Pipeline:
  1. PFP Analysis (Parameter Function Pointers)
     - Scan function declarations for function pointer parameters
     - Collect assigned functions from call sites
     - Resolve recursive fp_name references

  2. SFP Analysis (Struct Function Pointers)
     - Parse struct definitions containing function pointers
     - Extract assignments from struct initializations
     - Resolve recursive references (SFP internal + PFP cross-references)

Examples:
  # Basic usage
  python3 fp_analyzer.py --source-dir /path/to/preprocessed

  # Custom output paths
  python3 fp_analyzer.py --source-dir /path/to/preprocessed \\
      --pfp-out pfp.json --sfp-out sfp.json --all-out funcs.txt

  # Verbose mode
  python3 fp_analyzer.py --source-dir /path/to/preprocessed --verbose

Output Files:
  - pfp_resolved.json: Function pointer parameters with resolved assignments
  - sfp_resolved.json: Struct function pointers with resolved assignments  
  - all_assigned_functions.txt: Combined list of all assigned function names
        """
    )
    
    parser.add_argument(
        "--source-dir",
        required=True,
        help="Source directory containing preprocessed (.i) files"
    )
    parser.add_argument(
        "--pfp-out",
        default="pfp_resolved.json",
        help="Output path for PFP results (default: pfp_resolved.json)"
    )
    parser.add_argument(
        "--sfp-out",
        default="sfp_resolved.json",
        help="Output path for SFP results (default: sfp_resolved.json)"
    )
    parser.add_argument(
        "--all-out",
        default="all_assigned_functions.txt",
        help="Output path for all assigned functions list (default: all_assigned_functions.txt)"
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose output"
    )
    
    args = parser.parse_args()
    
    # Validate source directory
    if not os.path.isdir(args.source_dir):
        print(f"❌ Error: Source directory not found: {args.source_dir}")
        sys.exit(1)
    
    print("╔══════════════════════════════════════════════════════════════════════╗")
    print("║     Unified Function Pointer Analyzer for Preprocessed C Files       ║")
    print("╚══════════════════════════════════════════════════════════════════════╝")
    print(f"\nSource directory: {args.source_dir}")
    print(f"PFP output: {args.pfp_out}")
    print(f"SFP output: {args.sfp_out}")
    print(f"All functions output: {args.all_out}")
    
    # Step 1: PFP Analysis
    pfp_fp_names, pfp_map = analyze_pfp(
        source_dir=args.source_dir,
        output_path=args.pfp_out,
        verbose=args.verbose
    )
    
    # Step 2: SFP Analysis (using PFP results for cross-reference resolution)
    sfp_records = analyze_sfp(
        source_dir=args.source_dir,
        output_path=args.sfp_out,
        pfp_fp_names=pfp_fp_names,
        pfp_map=pfp_map,
        verbose=args.verbose
    )
    
    # Step 3: Extract all assigned functions
    sfp_fp_names = {rec.get("fp_name", "") for rec in sfp_records if rec.get("fp_name")}
    
    extract_all_assigned_functions(
        sfp_records=sfp_records,
        pfp_map=pfp_map,
        pfp_fp_names=pfp_fp_names,
        sfp_fp_names=sfp_fp_names,
        output_path=args.all_out
    )
    
    print("\n" + "=" * 70)
    print("✅ Analysis Complete!")
    print("=" * 70)


if __name__ == "__main__":
    main()