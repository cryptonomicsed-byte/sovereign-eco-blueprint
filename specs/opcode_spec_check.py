#!/usr/bin/env python3
"""Validate the blueprint's opcode INVENTORY against OSOVM + Techgnosis.

Default run checks current OSOVM main (network, read-only), its pinned generated
byte-probe result, source declarations and serving path, plus the local v2
Techgnosis compiler/bindings (read-only). Nonzero means inventory drift or a
broken proposal. Zero does NOT mean every opcode is implemented, that a proposed
cross-repo surface exists, or that the legacy Techgnosis VM is safe to execute.

    python3 specs/opcode_spec_check.py
    python3 specs/opcode_spec_check.py --self-test
    python3 specs/opcode_spec_check.py --offline  # no upstream freshness proof
"""
from __future__ import annotations

import argparse
import collections
import copy
import hashlib
import pathlib
import re
import subprocess
import sys
import tomllib
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
HOME = pathlib.Path.home()
OSOVM_URL = "https://github.com/cryptonomicsed-byte/OSOVM.git"
RAW = "https://raw.githubusercontent.com/cryptonomicsed-byte/OSOVM/"
HEX = re.compile(r"0x[0-9a-f]{2}\Z")


def fetch(path: str, rev: str) -> bytes:
    request = urllib.request.Request(RAW + rev + "/" + path,
                                     headers={"User-Agent": "blueprint-opcode-inventory"})
    with urllib.request.urlopen(request, timeout=45) as response:
        return response.read()


def git(*args: str) -> str:
    p = subprocess.run(["git", *args], text=True, capture_output=True, timeout=45,
                       check=True)
    return p.stdout.strip()


def byte_rows(rows: list[dict], label: str, failures: list[str]) -> dict[str, dict]:
    out = {}
    for row in rows:
        b = row.get("byte")
        if not isinstance(b, str) or not HEX.fullmatch(b):
            failures.append(f"{label}: invalid byte {b!r}")
        elif b in out:
            failures.append(f"{label}: duplicate byte {b}")
        else:
            out[b] = row
    return out


def declarations(source: str) -> dict[str, list[str]]:
    # Anchored to the Julia Dict entries, not comments. Aliases may share a byte.
    found = collections.defaultdict(list)
    for name, b in re.findall(r"(?m)^\s*:(\w+)\s*=>\s*(0x[0-9a-fA-F]{2})\b", source):
        found[b.lower()].append(name)
    return dict(found)


def validate(blueprint: dict, upstream: dict, proposals: dict, bindings: dict,
             decl: dict[str, list[str]] | None = None,
             dead: set[str] | None = None) -> list[str]:
    failures: list[str] = []
    local = byte_rows(blueprint["opcode"], "blueprint", failures)
    truth = byte_rows(upstream["opcode"], "OSOVM generated", failures)
    if set(local) != set(truth):
        failures.append(f"opcode bytes drift: missing={sorted(set(truth)-set(local))}, "
                        f"extra={sorted(set(local)-set(truth))}")
    for b in sorted(local.keys() & truth.keys()):
        x, y = local[b], truth[b]
        if x["names"] != y["names"]:
            failures.append(f"{b}: names {x['names']} != upstream {y['names']}")
        if x["dispatched"] != (y["status"] == "dispatched"):
            failures.append(f"{b}: dispatched flag contradicts upstream {y['status']}")
        if y["status"] == "unimplemented" and x["disposition"] != "unimplemented":
            failures.append(f"{b}: unimplemented byte mislabeled {x['disposition']}")
        if y["status"] == "dispatched" and x["disposition"] not in ("proposed_surface", "unbound"):
            failures.append(f"{b}: dispatched byte has invalid disposition {x['disposition']}")
        if dead is not None and x["vm_core_also"] != (b in dead):
            failures.append(f"{b}: unwired table presence drift")
    if upstream["meta"]["declared_bytes"] != len(truth) or upstream["meta"]["declared_names"] != sum(
        len(o["names"]) for o in truth.values()
    ):
        failures.append("upstream generated metadata contradicts its opcode entries")
    for status in ("dispatched", "unimplemented"):
        actual = sum(o["status"] == status for o in truth.values())
        if upstream["meta"].get(status) != actual:
            failures.append(f"upstream {status} metadata drift: {actual}")
    if decl is not None:
        if set(decl) != set(truth):
            failures.append(f"OSOVM source declarations differ from generated spec: "
                            f"missing={sorted(set(truth)-set(decl))}, extra={sorted(set(decl)-set(truth))}")
        for b in sorted(decl.keys() & truth.keys()):
            if sorted(decl[b]) != sorted(truth[b]["names"]):
                failures.append(f"{b}: OSOVM declaration {decl[b]} != generated {truth[b]['names']}")

    # Verify ACTUAL v2 compiler bindings by name, not the obsolete v1 byte map.
    listed = proposals["attribute"]
    by_attr = {}
    occupied = {}
    for row in listed:
        n, target, kind = row["name"], row["target_byte"], row["kind"]
        if n in by_attr:
            failures.append(f"Techgnosis proposal duplicates @{n}")
        by_attr[n] = row
        if kind not in ("exact", "semantic", "new", "drop", "directive"):
            failures.append(f"@{n}: invalid kind {kind}")
        bound = n in bindings["bind"]
        if row["bound_in_compiler"] != bound:
            failures.append(f"@{n}: bound_in_compiler flag contradicts Techgnosis v2")
        if kind in ("drop", "directive"):
            if target or bound or n not in bindings["not_an_opcode"]:
                failures.append(f"@{n}: non-opcode has a target or is not rejected by compiler")
        elif not HEX.fullmatch(target):
            failures.append(f"@{n}: invalid/missing target {target!r}")
        else:
            if target in occupied:
                failures.append(f"@{n} and @{occupied[target]} target the same byte {target}")
            occupied[target] = n
            if kind == "new" and target in truth:
                failures.append(f"@{n}: proposed new byte {target} is already declared")
            if kind != "new" and (target not in truth or truth[target]["status"] != "dispatched"):
                failures.append(f"@{n}: target {target} is not dispatched by OSOVM")
        if bound:
            name = bindings["bind"][n]
            matched = [b for b, op in truth.items() if name in op["names"]]
            if len(matched) != 1 or matched[0] != target or truth[matched[0]]["status"] != "dispatched":
                failures.append(f"@{n}: compiler binding {name} != proposed dispatched target {target}")
            if kind == "new":
                failures.append(f"@{n}: compiler binding cannot already occupy a 'new' byte")
    if len(listed) != proposals["meta"]["attributes"] or len(listed) != 27:
        failures.append("Techgnosis proposal row count/metadata drift")
    if set(bindings["bind"]) - set(by_attr) or set(bindings["not_an_opcode"]) - set(by_attr):
        failures.append("Techgnosis compiler contains unlisted attributes")
    if sum(o["bound_in_compiler"] for o in listed) != proposals["meta"]["compiler_bound"]:
        failures.append("compiler_bound metadata drift")
    if sum(o["kind"] in ("drop", "directive") for o in listed) != proposals["meta"]["not_opcodes"]:
        failures.append("not_opcodes metadata drift")
    if sum(o["kind"] not in ("drop", "directive") and not o["bound_in_compiler"]
           for o in listed) != proposals["meta"]["unbound_proposals"]:
        failures.append("unbound_proposals metadata drift")
    deleted = {o["byte"] for o in upstream.get("deleted", [])}
    if deleted & set(truth):
        failures.append(f"OSOVM deleted bytes still declared: {sorted(deleted & set(truth))}")
    for row in listed:
        if row["target_byte"] in deleted:
            failures.append(f"@{row['name']}: proposal targets deleted byte {row['target_byte']}")
    for macro, steps in bindings.get("macro", {}).items():
        for name in steps.get("steps", []):
            if not any(name in o["names"] and o["status"] == "dispatched" for o in truth.values()):
                failures.append(f"@{macro}: expansion step {name} does not dispatch")
    return failures


def self_test(bp: dict, upstream: dict, tgs: dict, bindings: dict) -> None:
    # Mutations must be independently rejected. The vendor copy is an offline
    # fixture here, not a freshness proof of upstream main.
    checks = 0
    base = validate(bp, upstream, tgs, bindings)
    if base:
        raise ValueError("offline baseline drift: " + "; ".join(base))
    def mutate(which, edit, expected):
        nonlocal checks
        copies = [copy.deepcopy(x) for x in (bp, upstream, tgs, bindings)]
        edit(copies[which]); errors = validate(*copies)
        if not any(expected in e for e in errors):
            raise AssertionError(f"mutant {expected!r} passed: {errors}")
        checks += 1
    mutate(0, lambda d: d["opcode"][0].update(names=["wrong"]), "names")
    mutate(0, lambda d: d["opcode"][0].update(dispatched=False), "dispatched flag")
    mutate(0, lambda d: d["opcode"].append(copy.deepcopy(d["opcode"][0])), "duplicate byte")
    mutate(2, lambda d: d["attribute"][-1].update(target_byte="0x2b"), "same byte")
    mutate(3, lambda d: d["bind"].update(veil="GENESIS_FLAW_TOKEN"), "compiler binding")
    mutate(2, lambda d: d["attribute"][0].update(target_byte="0x00"), "already declared")
    print(f"self-test: {checks} intentionally broken inventories rejected; baseline valid (offline)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true", help="use Techgnosis vendored spec; no OSOVM freshness proof")
    ap.add_argument("--self-test", action="store_true", help="offline mutation checks (not a deploy gate)")
    args = ap.parse_args()
    bp = tomllib.loads((HERE / "OPCODE_SPEC.toml").read_text())
    tgs = tomllib.loads((HERE / "TECHGNOSIS_OPCODES.toml").read_text())
    tg = HOME / "Techgnosis"
    vendored_raw = (tg / "spec/OPCODE_SPEC.toml").read_bytes()
    bindings = tomllib.loads((tg / "spec/TECHGNOSIS_BINDINGS.toml").read_text())
    compiler = (tg / "oso_compiler.jl").read_text()
    if args.self_test:
        self_test(bp, tomllib.loads(vendored_raw.decode()), tgs, bindings)
        return 0
    failures = []
    meta = bp["meta"]
    if git("-C", str(tg), "rev-parse", "HEAD") != meta["techgnosis_commit"]:
        failures.append("Techgnosis local checkout changed from recorded v2 revision")
    # A clean pin is not enough if those specific files were modified in-place.
    if git("-C", str(tg), "status", "--porcelain=v1", "--", "oso_compiler.jl",
           "spec/OPCODE_SPEC.toml", "spec/TECHGNOSIS_BINDINGS.toml"):
        failures.append("Techgnosis compiler/bindings/vendor spec modified since pinned HEAD")
    if "const OPCODE_MAP" in compiler or "function load_spec" not in compiler or "throw(CompileError" not in compiler:
        failures.append("Techgnosis compiler does not have the v2 name-binding / rejection shape")
    if args.offline:
        upstream_raw = vendored_raw
        decl, dead = None, None
        print("OFFLINE: upstream HEAD and OSOVM source unverified; not a publication gate")
    else:
        advertised = git("ls-remote", OSOVM_URL, meta["osovm_ref"]).split()
        if len(advertised) != 2 or advertised[0] != meta["osovm_commit"]:
            failures.append(f"OSOVM {meta['osovm_ref']} moved: advertised={advertised[:1]} "
                            f"snapshot={meta['osovm_commit']}; regenerate before publishing")
        rev = meta["osovm_commit"]
        upstream_raw = fetch("OPCODE_SPEC.toml", rev)
        source = fetch("src/opcodes.jl", rev).decode()
        server = fetch("src/server.jl", rev).decode()
        unwired = fetch("src/vm_core.UNWIRED.jl", rev).decode()
        decl = declarations(source)
        dead = {b.lower() for b, _ in re.findall(r"(0x[0-9a-fA-F]{2})\s*=>\s*(op_\w+)", unwired)}
        if 'include("oso_vm.jl")' not in server or 'include("vm_core' in server or "OsoVM.execute_instruction(vm, instr)" not in server:
            failures.append("OSOVM server dispatcher wiring changed")
        if not unwired.startswith("# ╔") or "UNWIRED" not in unwired[:300]:
            failures.append("secondary VM is no longer explicitly marked UNWIRED")
        print(f"OSOVM {meta['osovm_ref']} {rev}; Techgnosis {meta['techgnosis_commit']}")
    if hashlib.sha256(upstream_raw).hexdigest() != meta["osovm_spec_sha256"]:
        failures.append("OSOVM generated spec bytes differ from recorded SHA-256")
    if vendored_raw != upstream_raw:
        failures.append("Techgnosis vendored OPCODE_SPEC.toml differs from OSOVM generated spec")
    upstream = tomllib.loads(upstream_raw.decode())
    failures.extend(validate(bp, upstream, tgs, bindings, decl, dead))
    gap = [o["byte"] for o in upstream["opcode"] if o["status"] == "unimplemented"]
    counters = collections.Counter(o["disposition"] for o in bp["opcode"])
    print(f"inventory: {len(bp['opcode'])} bytes / {upstream['meta']['declared_names']} names; "
          f"{upstream['meta']['dispatched']} dispatched, {len(gap)} unimplemented")
    print(f"ecosystem proposals (NOT audited): {counters['proposed_surface']}; "
          f"unbound: {counters['unbound']}; unimplemented: {counters['unimplemented']}")
    print(f"Techgnosis v2: {len(bindings['bind'])} bound, "
          f"{tgs['meta']['unbound_proposals']} proposed but unbound, "
          f"{len(bindings['not_an_opcode'])} rejected directives/deletions")
    print("UNIMPLEMENTED (compatibility blockers, not inventory drift): " + ", ".join(gap))
    print("NOTICE: 0x66 is SEER in the declaration but PROPHET in the VM comment; "
          "the handler reads/writes vm.seers and returns 'seer'.")
    print("NOTICE: vm_core.UNWIRED.jl is a test harness, not the /run dispatcher; "
          "Techgnosis/oso_vm.jl is a separate legacy byte dispatcher.")
    for failure in failures:
        print("FAIL " + failure)
    print(f"{len(failures)} inventory failure(s); NOT a runtime/security/integration gate")
    return min(len(failures), 125)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError, subprocess.SubprocessError, tomllib.TOMLDecodeError) as e:
        sys.exit(f"inventory check aborted (not green): {e}")
