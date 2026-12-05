import json
import os
import shutil
import subprocess
import sys
from typing import Optional

from Parser.sfi_file_parser import parse_file


def get_version(view8_dir, file_name):
    # Define the relative path to the binary
    binary_path = os.path.join(view8_dir, 'Bin', 'VersionDetector.exe')

    # Ensure the binary exists
    if not os.path.isfile(binary_path):
        raise FileNotFoundError(f"The binary '{binary_path}' does not exist.")

    # Call the binary with the file name as argument
    try:
        result = subprocess.run([binary_path, '-f', file_name], capture_output=True, text=True, check=True)
        # Return the output from the binary
        return result.stdout.strip()
    except subprocess.CalledProcessError:
        raise RuntimeError(f"Failed to detect version for file {file_name}.")


def find_d8_binary(d8_path: Optional[str] = None, d8_dir: Optional[str] = None) -> Optional[str]:
    """Find a usable d8 binary from arguments, environment variables, or PATH."""
    if d8_path and os.path.isfile(d8_path):
        return d8_path

    env_d8 = os.environ.get("JSC_D8") or os.environ.get("D8_PATH")
    if env_d8 and os.path.isfile(env_d8):
        return env_d8

    if d8_dir and os.path.isdir(d8_dir):
        for entry in sorted(os.listdir(d8_dir), reverse=True):
            full = os.path.join(d8_dir, entry)
            if os.path.isfile(full) and os.access(full, os.X_OK) and ("d8" in entry):
                return full

    return shutil.which("d8")


def run_disassembler_binary(binary_path, file_name, out_file_name):
    # Ensure the binary exists
    if not os.path.isfile(binary_path):
        raise FileNotFoundError(
            f"The binary '{binary_path}' does not exist. "
            "You can specify a path to a disassembler or d8 binary using --path (-p) or --d8."
        )

    real_bin = os.path.realpath(os.path.abspath(binary_path))
    bin_home = os.path.dirname(real_bin)
    bin_name = os.path.basename(real_bin).lower()

    # Open the output file in write mode
    with open(out_file_name, 'w', encoding="utf-8", errors="replace") as outfile:
        if "d8" in bin_name:
            abs_input = os.path.abspath(file_name)
            cmd = [real_bin, "-e", f"loadjsc({json.dumps(abs_input)})"]
        else:
            cmd = [real_bin, os.path.abspath(file_name)]

        result = subprocess.run(
            cmd,
            cwd=bin_home,
            stdout=outfile,
            stderr=subprocess.PIPE,
            text=True,
            timeout=60,
        )

        # Treat only non-zero exit codes as failure. Some tools may emit warnings to stderr on success.
        if result.returncode != 0:
            err = (result.stderr or "").strip()
            raise RuntimeError(
                f"Binary execution failed with status code {result.returncode}." + (f" Stderr: {err}" if err else "")
            )

        if result.stderr:
            sys.stderr.write(f"[!] Disassembler stderr: {result.stderr.strip()}\n")


def parse_v8cache_file(file_name, out_name, view8_dir, binary_path, d8_dir=None):
    if not binary_path:
        if d8_dir:
            binary_path = find_d8_binary(d8_dir=d8_dir)
        elif sys.platform != "win32":
            binary_path = find_d8_binary()

    if not binary_path:
        print("Detecting version.")
        version = get_version(view8_dir, file_name)
        print(f"Detected version: {version}.")
        binary_name = f"{version}.exe"
        binary_path = os.path.join(view8_dir, 'Bin', binary_name)

    print(f"Executing disassembler binary: {binary_path}.")
    run_disassembler_binary(binary_path, file_name, out_name)
    print("Disassembly completed successfully.")


def parse_disassembled_file(out_name):
    print("Parsing disassembled file.")
    all_func = parse_file(out_name)
    print("Parsing completed successfully.")
    return all_func
