#!/usr/bin/env python3
# utf-8

"""
Extract function signatures from declaration files and add func_signature to JSON.

Function signature = (return_type, [param_types])

Supports:
- Directory with individual .txt files (one declaration per file)
- Single .txt file with multiple declarations (one per line)
- Several of the above: --declarations may be repeated. Earlier sources take
  precedence; use a later file for declarations that are not in the
  project sources (e.g. library functions such as `free` reported by the
  analyzer as extern targets).

The 'unknown' group (functions without a declaration) is NOT a signature:
`n_signatures` counts only real signatures, and the Step 6/7 generators
use the same rule when deciding whether an FP has multiple signatures.

Usage:
    python3 5_add_func_signatures.py --json sfp_merged.json --declarations ./definitions -o sfp_with_signature.json
    python3 5_add_func_signatures.py --json sfp_merged.json --declarations ./definitions \
        --declarations extern_declarations.txt -o sfp_with_signature.json
"""

import argparse
import json
import os
import re
import sys
from typing import Dict, List, Tuple, Optional
from collections import defaultdict


def parse_declaration(decl: str) -> Optional[Tuple[str, str, List[str]]]:
    """
    Parse a function declaration to extract return type, function name, and parameter types.
    
    Input: "ngx_int_t ngx_http_handler(ngx_http_request_t *r);"
    Output: ("ngx_int_t", "ngx_http_handler", ["ngx_http_request_t *"])
    """
    decl = decl.strip()
    if not decl:
        return None
    
    # Remove trailing semicolon
    decl = decl.rstrip(';').strip()
    
    # Find the parameter list (last parentheses pair)
    paren_depth = 0
    param_start = -1
    param_end = -1
    
    for i in range(len(decl) - 1, -1, -1):
        if decl[i] == ')':
            if paren_depth == 0:
                param_end = i
            paren_depth += 1
        elif decl[i] == '(':
            paren_depth -= 1
            if paren_depth == 0:
                param_start = i
                break
    
    if param_start == -1 or param_end == -1:
        return None
    
    # Extract parts
    prefix = decl[:param_start].strip()
    params_str = decl[param_start+1:param_end].strip()
    
    # Split prefix into return type and function name
    # Function name is the last identifier before '('
    # Handle pointer return types like "u_char *func_name"
    
    # Try to find function name (last word, possibly preceded by *)
    # Pattern: return_type [*...] func_name
    prefix_match = re.match(r'^(.+?)\s+(\**)(\w+)$', prefix)
    if not prefix_match:
        # Try simpler pattern
        prefix_match = re.match(r'^(\w+(?:\s+\w+)*)\s+(\**)(\w+)$', prefix)
        if not prefix_match:
            return None
    
    return_type = prefix_match.group(1).strip()
    ptr_prefix = prefix_match.group(2)  # asterisks attached to function name
    func_name = prefix_match.group(3)
    
    # If there are asterisks before function name, they belong to return type
    if ptr_prefix:
        return_type = return_type + ' ' + ptr_prefix
    
    # Normalize return type
    return_type = normalize_type(return_type)
    
    # Parse parameters
    param_types = parse_parameters(params_str)
    
    return (return_type, func_name, param_types)


def normalize_type(type_str: str) -> str:
    """
    Normalize a type string.
    Remove variable names, keep only type information.
    """
    type_str = type_str.strip()
    
    # Normalize whitespace
    type_str = re.sub(r'\s+', ' ', type_str)
    
    # Normalize pointer spacing: "char *" -> "char *", "char*" -> "char *"
    type_str = re.sub(r'\s*\*\s*', ' *', type_str)
    type_str = re.sub(r'\s+', ' ', type_str).strip()
    
    return type_str


def parse_parameters(params_str: str) -> List[str]:
    """
    Parse parameter list and extract types only.
    
    Input: "ngx_http_request_t *r, ngx_int_t n"
    Output: ["ngx_http_request_t *", "ngx_int_t"]
    """
    params_str = params_str.strip()
    
    if not params_str or params_str == 'void':
        return ['void']
    
    # Split by comma, handling nested parentheses (for function pointer params)
    params = []
    current = []
    depth = 0
    
    for char in params_str:
        if char == '(':
            depth += 1
            current.append(char)
        elif char == ')':
            depth -= 1
            current.append(char)
        elif char == ',' and depth == 0:
            params.append(''.join(current).strip())
            current = []
        else:
            current.append(char)
    
    if current:
        params.append(''.join(current).strip())
    
    # Extract type from each parameter
    param_types = []
    for param in params:
        param_type = extract_type_from_param(param)
        if param_type:
            param_types.append(param_type)
    
    return param_types if param_types else ['void']


def extract_type_from_param(param: str) -> str:
    """
    Extract type from a parameter declaration.
    
    Input: "ngx_http_request_t *r" -> "ngx_http_request_t *"
    Input: "int count" -> "int"
    Input: "void (*handler)(int)" -> "void (*)(int)"  (function pointer)
    Input: "void *UNUSED ( data )" -> "void *"  (UNUSED macro)
    Input: "int UNUSED ( datasize )" -> "int"  (UNUSED macro)
    """
    param = param.strip()
    
    if not param:
        return ''
    
    # Handle "..." (variadic)
    if param == '...':
        return '...'
    
    # Remove UNUSED(...) macro - handles "type UNUSED ( name )" or "type *UNUSED ( name )"
    # Pattern: UNUSED ( identifier ) at the end
    unused_match = re.search(r'\s*UNUSED\s*\(\s*\w+\s*\)\s*$', param)
    if unused_match:
        param = param[:unused_match.start()].strip()
        # After removing UNUSED, param should be just the type
        return normalize_type(param)
    
    # Handle function pointer: type (*name)(args) or type (*)(args)
    fp_match = re.match(r'^(.+?)\(\s*\*\s*(\w*)\s*\)\s*\((.+)\)$', param)
    if fp_match:
        ret_type = normalize_type(fp_match.group(1))
        fp_params = fp_match.group(3)
        # Parse inner parameters recursively
        inner_types = parse_parameters(fp_params)
        inner_str = ', '.join(inner_types)
        return f"{ret_type} (*)({inner_str})"
    
    # Handle array parameter: type name[size] or type name[]
    array_match = re.match(r'^(.+?)\s+(\w+)\s*\[.*\]$', param)
    if array_match:
        base_type = normalize_type(array_match.group(1))
        return f"{base_type} *"  # Arrays decay to pointers
    
    # Normal parameter: separate type and name
    # Split by whitespace and find type vs name
    tokens = param.split()
    
    if len(tokens) == 1:
        # Just a type like "void" or "int"
        return normalize_type(tokens[0])
    
    # Check if last token is an identifier (the variable name)
    last = tokens[-1]
    
    # If last token starts with *, it's part of pointer type attached to name
    # e.g., "*r" in "ngx_request_t *r"
    if last.startswith('*'):
        # asterisks are part of type, identifier follows
        ptr_part = ''
        name_part = last
        while name_part.startswith('*'):
            ptr_part += '*'
            name_part = name_part[1:]
        
        # Type is everything before + ptr_part
        type_part = ' '.join(tokens[:-1]) + ' ' + ptr_part
        return normalize_type(type_part)
    
    # Last token is pure identifier (variable name)
    if len(tokens) >= 2:
        type_tokens = tokens[:-1]
        type_str = ' '.join(type_tokens)
        return normalize_type(type_str)
    
    return normalize_type(param)


def load_declarations_from_file(filepath: str, verbose: bool = False) -> Dict[str, Tuple[str, List[str]]]:
    """
    Load declarations from a single file (one declaration per line).
    Returns: {func_name: (return_type, [param_types])}
    """
    func_signatures = {}
    
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except Exception as e:
        print(f"[ERROR] Failed to read {filepath}: {e}", file=sys.stderr)
        return func_signatures
    
    for line_num, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith('//') or line.startswith('#'):
            continue
        
        parsed = parse_declaration(line)
        if parsed:
            ret_type, func_name, param_types = parsed
            func_signatures[func_name] = (ret_type, param_types)
            
            if verbose:
                sig_str = f"{ret_type} ({', '.join(param_types)})"
                print(f"[PARSED] {func_name}: {sig_str}")
        else:
            if verbose:
                print(f"[WARN] Line {line_num}: Failed to parse: {line[:80]}")
    
    return func_signatures


def load_declarations_from_dir(decl_dir: str, verbose: bool = False) -> Dict[str, Tuple[str, List[str]]]:
    """
    Load all declaration files from directory.
    Returns: {func_name: (return_type, [param_types])}
    """
    func_signatures = {}
    
    for filename in os.listdir(decl_dir):
        if not filename.endswith('.txt'):
            continue
        
        func_name = filename[:-4]  # Remove .txt
        filepath = os.path.join(decl_dir, filename)
        
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                decl = f.read().strip()
            
            parsed = parse_declaration(decl)
            if parsed:
                ret_type, parsed_name, param_types = parsed
                # Use filename as authoritative name
                func_signatures[func_name] = (ret_type, param_types)
                
                if verbose:
                    sig_str = f"{ret_type} ({', '.join(param_types)})"
                    print(f"[PARSED] {func_name}: {sig_str}")
            else:
                if verbose:
                    print(f"[WARN] Failed to parse: {func_name}")
                    print(f"       Declaration: {decl[:100]}")
                    
        except Exception as e:
            if verbose:
                print(f"[ERROR] Failed to read {filepath}: {e}")
    
    return func_signatures


def load_declarations(decl_path: str, verbose: bool = False) -> Dict[str, Tuple[str, List[str]]]:
    """
    Load declarations from either a directory or a single file.
    """
    if os.path.isdir(decl_path):
        if verbose:
            print(f"[INFO] Loading from directory: {decl_path}")
        return load_declarations_from_dir(decl_path, verbose)
    elif os.path.isfile(decl_path):
        if verbose:
            print(f"[INFO] Loading from file: {decl_path}")
        return load_declarations_from_file(decl_path, verbose)
    else:
        print(f"[ERROR] Path not found: {decl_path}", file=sys.stderr)
        return {}


def load_all_declarations(decl_paths: List[str], verbose: bool = False) -> Dict[str, Tuple[str, List[str]]]:
    """
    Load several declaration sources. The first source that declares a
    function wins; later conflicting declarations are reported.
    """
    merged: Dict[str, Tuple[str, List[str]]] = {}
    for path in decl_paths:
        loaded = load_declarations(path, verbose)
        added = conflicts = 0
        for name, sig in loaded.items():
            if name not in merged:
                merged[name] = sig
                added += 1
            elif merged[name] != sig:
                conflicts += 1
                if verbose:
                    print(f"[WARN] {name}: declaration in {path} differs; keeping the earlier one")
        print(f"   {path}: {len(loaded)} declarations ({added} new, {conflicts} conflicting)")
    return merged


def signature_to_string(ret_type: str, param_types: List[str]) -> str:
    """Convert signature to string format"""
    params_str = ', '.join(param_types)
    return f"{ret_type} ({params_str})"


def add_signatures_to_json(json_data: List[Dict], func_signatures: Dict[str, Tuple[str, List[str]]], verbose: bool = False) -> List[Dict]:
    """
    Add func_signature field to each entry in JSON data.
    Also group assigned_fn by their signatures.
    """
    result = []
    
    for entry in json_data:
        new_entry = entry.copy()
        assigned_fn = entry.get('assigned_fn', [])
        
        # Group functions by signature
        sig_groups = defaultdict(list)
        unknown_funcs = []
        
        for func in assigned_fn:
            if func in ('NULL', '0'):
                continue
            
            if func in func_signatures:
                ret_type, param_types = func_signatures[func]
                sig_str = signature_to_string(ret_type, param_types)
                sig_groups[sig_str].append(func)
            else:
                unknown_funcs.append(func)
        
        # Build func_signature field
        func_signature = {}
        for sig_str, funcs in sorted(sig_groups.items()):
            func_signature[sig_str] = sorted(funcs)
        
        if unknown_funcs:
            func_signature['unknown'] = sorted(unknown_funcs)
        
        new_entry['func_signature'] = func_signature
        # number of real signatures ('unknown' is not counted)
        new_entry['n_signatures'] = len(sig_groups)
        
        if verbose and len(sig_groups) > 1:
            print(f"[INFO] {entry.get('fp_name', 'unknown')}: {len(sig_groups)} different signatures")
        
        result.append(new_entry)
    
    return result


def print_signature_stats(json_data: List[Dict]):
    """Print statistics about signatures"""
    print("\n=== Signature Statistics ===")
    
    # Collect all signatures across all fps
    all_signatures = defaultdict(int)
    fp_with_multiple_sigs = []
    unknown_count = 0
    
    for entry in json_data:
        func_sig = entry.get('func_signature', {})
        sig_count = len([k for k in func_sig.keys() if k != 'unknown'])
        
        if sig_count > 1:
            fp_with_multiple_sigs.append((entry.get('fp_name', 'unknown'), sig_count))
        
        for sig, funcs in func_sig.items():
            if sig == 'unknown':
                unknown_count += len(funcs)
            else:
                all_signatures[sig] += len(funcs)
    
    print(f"\nUnique signatures: {len(all_signatures)}")
    print(f"FPs with multiple signatures: {len(fp_with_multiple_sigs)}")
    print(f"Functions with unknown signature: {unknown_count}")
    
    if fp_with_multiple_sigs:
        print("\nFPs with multiple signatures:")
        for fp_name, count in sorted(fp_with_multiple_sigs, key=lambda x: -x[1])[:10]:
            print(f"  {fp_name}: {count} signatures")
    
    print("\nTop 10 most common signatures:")
    for sig, count in sorted(all_signatures.items(), key=lambda x: -x[1])[:10]:
        print(f"  [{count:3d}] {sig}")


def main():
    parser = argparse.ArgumentParser(
        description="Add function signatures to JSON from declaration files"
    )
    parser.add_argument(
        "--json",
        required=True,
        help="Input JSON file (sfp/pfp_resolved.json, or sfp/pfp_merged.json from 3_1)"
    )
    parser.add_argument(
        "--declarations",
        required=True,
        action="append",
        help="Directory containing declaration .txt files OR single .txt file with all "
             "declarations. Repeatable; earlier sources take precedence."
    )
    parser.add_argument(
        "-o", "--output",
        required=True,
        help="Output JSON file"
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Verbose output"
    )
    
    args = parser.parse_args()
    
    # Load declarations
    print(f"📂 Loading declarations from: {', '.join(args.declarations)}")
    func_signatures = load_all_declarations(args.declarations, args.verbose)
    print(f"   Loaded {len(func_signatures)} function signatures")
    
    if not func_signatures:
        print("[WARN] No function signatures loaded!", file=sys.stderr)
    
    # Load JSON
    print(f"\n📂 Loading JSON from: {args.json}")
    try:
        with open(args.json, 'r', encoding='utf-8') as f:
            json_data = json.load(f)
    except Exception as e:
        print(f"[ERROR] Failed to load JSON: {e}", file=sys.stderr)
        sys.exit(1)
    
    print(f"   Loaded {len(json_data)} entries")
    
    # Add signatures
    print(f"\n🔧 Adding func_signature to entries...")
    result = add_signatures_to_json(json_data, func_signatures, args.verbose)
    
    # Save result
    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    
    print(f"\n💾 Saved to: {args.output}")
    
    # Print statistics
    print_signature_stats(result)
    
    print("\n✅ Done!")


if __name__ == "__main__":
    main()