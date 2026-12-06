"""Terminal, JSON, Markdown, and offline dark-mode HTML Cryptographic Reproducibility Receipt reporters."""

from __future__ import annotations

import html
import json
from typing import Any

from .models import (
    ALIAS,
    DIRTY_GIT_STATE,
    ENV_DRIFT,
    INPUT_MISMATCH,
    NOT_RUN,
    OUTPUT_MISMATCH,
    PROJECT_NAME,
    RUN_FAILED,
    VERIFIED_EXACT,
    VERIFIED_WITHIN_TOLERANCE,
    VERSION,
    Receipt,
    ReceiptDiff,
    VerificationResult,
)
from .safe_bundler import BundleReport

STATUS_COLORS: dict[str, str] = {
    VERIFIED_EXACT: "#10B981",
    VERIFIED_WITHIN_TOLERANCE: "#22D3EE",
    DIRTY_GIT_STATE: "#F59E0B",
    ENV_DRIFT: "#F59E0B",
    INPUT_MISMATCH: "#EF4444",
    OUTPUT_MISMATCH: "#EF4444",
    RUN_FAILED: "#EF4444",
    NOT_RUN: "#94A3B8",
}


def _short_sha(sha: str | None) -> str:
    if not sha:
        return "none"
    return sha[:12]


def render_capture_terminal(receipt: Receipt, *, verbose: bool = False, quiet: bool = False) -> str:
    if quiet:
        return (
            f"{receipt.receipt_id} | exit={receipt.execution.exit_code} | "
            f"inputs={len(receipt.inputs)} outputs={len(receipt.outputs)} | "
            f"git={_short_sha(receipt.git.commit_sha)}{'*' if receipt.git.dirty else ''}\n"
        )
    lines = [
        f"=== {PROJECT_NAME} v{VERSION} — Capture Receipt ===",
        f"Receipt ID: {receipt.receipt_id}",
        f"Created:    {receipt.created_at_utc}",
        f"Command:    {receipt.execution.command}",
        f"Exit Code:  {receipt.execution.exit_code} ({receipt.execution.duration_seconds}s)",
        f"Seed:       {receipt.execution.seed if receipt.execution.seed is not None else 'undeclared'}",
        f"Git:        {_short_sha(receipt.git.commit_sha)} (branch={receipt.git.branch or 'N/A'}, dirty={receipt.git.dirty})",
        f"Env:        Python {receipt.environment.python_version} on {receipt.environment.os_name} {receipt.environment.machine} ({len(receipt.environment.packages)} pkgs)",
        "",
        f"Inputs ({len(receipt.inputs)}):",
    ]
    for rec in receipt.inputs:
        lines.append(f"  [IN ] {rec.path}  sha256={_short_sha(rec.sha256)}  bytes={rec.size_bytes}")
    lines.append(f"Outputs ({len(receipt.outputs)}):")
    for rec in receipt.outputs:
        lines.append(f"  [OUT] {rec.path}  sha256={_short_sha(rec.sha256)}  bytes={rec.size_bytes}")
    if receipt.notes:
        lines.append("")
        lines.append("Notary Notes:")
        for n in receipt.notes:
            lines.append(f"  - {n}")
    if verbose and receipt.execution.stdout_preview:
        lines.append("")
        lines.append("Stdout Preview:")
        lines.append(receipt.execution.stdout_preview.rstrip())
    return "\n".join(lines) + "\n"


def render_capture_markdown(receipt: Receipt) -> str:
    lines = [
        f"# {PROJECT_NAME} — `{receipt.receipt_id}`",
        "",
        f"- **Created (UTC)**: `{receipt.created_at_utc}`",
        f"- **Command**: `{receipt.execution.command}`",
        f"- **Exit Code**: `{receipt.execution.exit_code}` ({receipt.execution.duration_seconds}s)",
        f"- **Seed**: `{receipt.execution.seed}`",
        f"- **Git**: `{receipt.git.commit_sha or 'N/A'}` (`branch={receipt.git.branch or 'N/A'}`, `dirty={receipt.git.dirty}`)",
        f"- **Environment**: Python `{receipt.environment.python_version}` on `{receipt.environment.os_name} {receipt.environment.machine}`",
        "",
        "## Artifact Hash Ledger",
        "",
        "| Role | Path | SHA-256 | Bytes | Rows/Lines |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    for rec in [*receipt.inputs, *receipt.outputs]:
        cnt = rec.row_count if rec.row_count is not None else rec.line_count
        lines.append(f"| `{rec.role}` | `{rec.path}` | `{rec.sha256 or 'MISSING'}` | {rec.size_bytes} | {cnt if cnt is not None else '-'} |")
    if receipt.notes:
        lines.append("")
        lines.append("## Notary Notes")
        for n in receipt.notes:
            lines.append(f"- {n}")
    return "\n".join(lines) + "\n"


def render_verify_terminal(res: VerificationResult, *, verbose: bool = False, quiet: bool = False) -> str:
    if quiet:
        return f"[{res.status}] {res.receipt_id} — {res.notary_quip}\n"

    lines = [
        f"=== {PROJECT_NAME} v{VERSION} — Verification Ledger ===",
        f"Verdict:    [{res.status}]",
        f"Notary:     {res.notary_quip}",
        f"Receipt:    {res.receipt_path} ({res.receipt_id})",
        f"Rerun:      {'yes' if res.rerun_executed else 'disk-only'} (rtol={res.rtol}, atol={res.atol})",
        "",
        "Checks:",
    ]
    for c in res.checks:
        lines.append(f"  [{c.status:<4}] {c.name:<18} {c.detail}")

    if res.input_diffs:
        lines.append("")
        lines.append("Input Discrepancies:")
        for d in res.input_diffs:
            lines.append(f"  - {d['path']}: {d['reason']} (expected={_short_sha(d.get('expected'))}, actual={_short_sha(d.get('actual'))})")

    if res.output_diffs:
        lines.append("")
        lines.append("Output Discrepancies:")
        for d in res.output_diffs:
            extra = f" — {d['detail']}" if d.get("detail") else ""
            lines.append(f"  - {d['path']}: {d['reason']}{extra}")

    if verbose and res.env_diffs:
        lines.append("")
        lines.append("Environment Drift Details:")
        for d in res.env_diffs[:15]:
            lines.append(f"  - {d['key']}: expected={d['expected']} actual={d['actual']}")

    if verbose and res.git_diffs:
        lines.append("")
        lines.append("Git State Details:")
        for d in res.git_diffs:
            lines.append(f"  - {d['field']}: expected={d['expected']} actual={d['actual']}")

    return "\n".join(lines) + "\n"


def render_verify_markdown(res: VerificationResult) -> str:
    lines = [
        f"# {PROJECT_NAME} Verification — `{res.status}`",
        "",
        f"> {res.notary_quip}",
        "",
        f"- **Receipt**: `{res.receipt_path}` (`{res.receipt_id}`)",
        f"- **Mode**: `{'bounded rerun' if res.rerun_executed else 'disk verification'}`",
        f"- **Tolerance**: `rtol={res.rtol}`, `atol={res.atol}`",
        "",
        "## Checks",
        "",
        "| Check | Status | Detail |",
        "| --- | --- | --- |",
    ]
    for c in res.checks:
        lines.append(f"| `{c.name}` | **{c.status}** | {c.detail} |")
    if res.output_diffs:
        lines.extend(["", "## Output Notes", ""])
        for d in res.output_diffs:
            lines.append(f"- `{d['path']}`: `{d['reason']}` {d.get('detail', '')}")
    return "\n".join(lines) + "\n"


def render_diff_terminal(diff: ReceiptDiff, *, verbose: bool = False, quiet: bool = False) -> str:
    if quiet:
        return f"{'IDENTICAL' if diff.identical else 'DIFFERENT'} | {diff.summary}\n"
    lines = [
        f"=== {PROJECT_NAME} v{VERSION} — Receipt Diff ===",
        f"Receipt A: {diff.receipt_a}",
        f"Receipt B: {diff.receipt_b}",
        f"Summary:   {diff.summary}",
    ]
    sections = [
        ("Git Changes", diff.git_changes),
        ("Execution Changes", diff.execution_changes),
        ("Environment Changes", diff.env_changes),
        ("Input Changes", diff.input_changes),
        ("Output Changes", diff.output_changes),
    ]
    for title, items in sections:
        if not items:
            continue
        lines.append(f"\n{title} ({len(items)}):")
        limit = len(items) if verbose else 12
        for item in items[:limit]:
            lines.append(f"  - {json.dumps(item)}")
        if len(items) > limit:
            lines.append(f"  ... ({len(items) - limit} more; pass --verbose to expand)")
    return "\n".join(lines) + "\n"


def render_diff_markdown(diff: ReceiptDiff) -> str:
    lines = [
        f"# {PROJECT_NAME} Diff",
        "",
        f"- **Receipt A**: `{diff.receipt_a}`",
        f"- **Receipt B**: `{diff.receipt_b}`",
        f"- **Result**: {diff.summary}",
        "",
    ]
    for title, items in (
        ("Git", diff.git_changes),
        ("Execution", diff.execution_changes),
        ("Environment", diff.env_changes),
        ("Inputs", diff.input_changes),
        ("Outputs", diff.output_changes),
    ):
        if items:
            lines.append(f"## {title} Changes")
            for item in items:
                lines.append(f"- `{json.dumps(item)}`")
            lines.append("")
    return "\n".join(lines) + "\n"


def render_bundle_terminal(report: BundleReport, *, quiet: bool = False) -> str:
    if quiet:
        return f"Bundle: {report.bundle_path} ({len(report.included_files)} included, {len(report.blocked_files)} blocked)\n"
    lines = [
        f"=== {PROJECT_NAME} v{VERSION} — Safe Artifact Bundle ===",
        f"Bundle:   {report.bundle_path}{' [DRY-RUN]' if report.dry_run else ''}",
        f"Receipt:  {report.receipt_id}",
        f"Total:    {report.total_bytes} byte(s) across {len(report.included_files)} file(s)",
        "",
        "Included (Allowlisted):",
    ]
    for item in report.included_files:
        lines.append(f"  [PACK] {item['path']} ({item['role']}, {item['size_bytes']} B)")
    if report.blocked_files:
        lines.append("")
        lines.append("Hard-Blocked / Skipped:")
        for item in report.blocked_files:
            lines.append(f"  [DENY] {item['path']} ({item['reason']})")
    return "\n".join(lines) + "\n"


def render_bundle_markdown(report: BundleReport) -> str:
    lines = [
        f"# {PROJECT_NAME} Bundle Manifest",
        "",
        f"- **Archive**: `{report.bundle_path}`",
        f"- **Receipt ID**: `{report.receipt_id}`",
        f"- **Dry Run**: `{report.dry_run}`",
        "",
        "## Included Files",
        "",
        "| File | Role | Bytes |",
        "| --- | --- | ---: |",
    ]
    for item in report.included_files:
        lines.append(f"| `{item['path']}` | `{item['role']}` | {item['size_bytes']} |")
    if report.blocked_files:
        lines.extend(["", "## Blocked Files", ""])
        for item in report.blocked_files:
            lines.append(f"- `{item['path']}` (`{item['reason']}`)")
    return "\n".join(lines) + "\n"


def render_json_payload(obj: Any) -> str:
    if hasattr(obj, "to_dict"):
        obj = obj.to_dict()
    return json.dumps(obj, indent=2) + "\n"


def render_html_receipt(
    *,
    receipt: Receipt,
    verification: VerificationResult | None = None,
    receipt_filename: str = "repro-receipt.json",
) -> str:
    """Single-file offline dark-mode Cryptographic Reproducibility Receipt (zero external CDNs)."""
    status = verification.status if verification else ("RUN_FAILED" if receipt.execution.exit_code not in (0, None) else VERIFIED_EXACT)
    quip = verification.notary_quip if verification else "Captured and sealed by the Repro Receipt notary."
    badge_color = STATUS_COLORS.get(status, "#94A3B8")

    payload = {
        "status": status,
        "quip": quip,
        "receipt": receipt.to_dict(),
        "verification": verification.to_dict() if verification else None,
        "commands": {
            "verify_disk": f"{ALIAS} verify --receipt {receipt_filename}",
            "verify_rerun": f"{ALIAS} verify --receipt {receipt_filename} --rerun --rtol 1e-5 --atol 1e-8",
            "bundle": f"{ALIAS} bundle --receipt {receipt_filename} --bundle-out repro-bundle.zip",
            "ci": f"{ALIAS} ci-template --receipt {receipt_filename} --output .github/workflows/repro-verify.yml",
        },
    }
    data_json = json.dumps(payload).replace("</", "<\\/")

    esc_id = html.escape(receipt.receipt_id)
    esc_status = html.escape(status)
    esc_quip = html.escape(quip)
    esc_cmd = html.escape(receipt.execution.command)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{PROJECT_NAME} — Cryptographic Reproducibility Receipt ({esc_id})</title>
<style>
  :root {{
    --bg: #070b14; --panel: #0f172a; --panel-alt: #131f38; --border: #1e293b;
    --text: #f1f5f9; --muted: #94a3b8; --accent: #22d3ee; --ok: #10b981;
    --warn: #f59e0b; --fail: #ef4444; --badge: {badge_color};
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
  header {{ padding: 22px 32px; border-bottom: 1px solid var(--border); background: linear-gradient(135deg, #0b1120 0%, #0f172a 100%); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px; }}
  .brand h1 {{ margin: 0; font-size: 1.4rem; letter-spacing: -0.02em; display: flex; align-items: center; gap: 10px; }}
  .brand .sub {{ margin: 4px 0 0; color: var(--muted); font-size: 0.88rem; }}
  .seal {{ background: var(--panel-alt); border: 2px solid var(--badge); border-radius: 12px; padding: 12px 18px; min-width: 260px; }}
  .seal-badge {{ display: inline-block; background: var(--badge); color: #041019; font-weight: 800; font-size: 0.82rem; padding: 3px 10px; border-radius: 999px; letter-spacing: 0.04em; }}
  .seal-quip {{ margin: 6px 0 0; font-size: 0.84rem; color: var(--text); }}
  main {{ max-width: 1200px; margin: 0 auto; padding: 24px 32px 64px; }}
  h2 {{ font-size: 1rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--accent); margin: 26px 0 12px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 12px; }}
  .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }}
  .card .lbl {{ font-size: 0.76rem; text-transform: uppercase; color: var(--muted); letter-spacing: 0.05em; }}
  .card .val {{ font-size: 1.05rem; font-weight: 600; margin-top: 4px; word-break: break-word; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.84rem; }}
  .cmd-box {{ background: #030712; border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; color: #e2e8f0; overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; background: var(--panel); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); font-size: 0.86rem; vertical-align: top; }}
  th {{ background: var(--panel-alt); color: var(--muted); font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.05em; }}
  .pill {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 0.72rem; font-weight: 700; text-transform: uppercase; }}
  .pill-PASS, .pill-EXACT {{ background: rgba(16,185,129,0.18); color: #34d399; border: 1px solid rgba(16,185,129,0.4); }}
  .pill-WARN, .pill-WITHIN_TOLERANCE {{ background: rgba(34,211,238,0.16); color: #22d3ee; border: 1px solid rgba(34,211,238,0.4); }}
  .pill-FAIL, .pill-MISMATCH, .pill-MISSING {{ background: rgba(239,68,68,0.18); color: #f87171; border: 1px solid rgba(239,68,68,0.4); }}
  .pill-SKIP {{ background: rgba(148,163,184,0.16); color: #cbd5e1; border: 1px solid rgba(148,163,184,0.35); }}
  .pill-input {{ background: rgba(99,102,241,0.18); color: #a5b4fc; }}
  .pill-output {{ background: rgba(16,185,129,0.16); color: #6ee7b7; }}
  .copy-row {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px; margin-bottom: 8px; }}
  .copy-btn {{ background: var(--panel-alt); color: var(--accent); border: 1px solid var(--accent); border-radius: 6px; padding: 5px 11px; cursor: pointer; font-size: 0.8rem; font-weight: 600; white-space: nowrap; }}
  .copy-btn:hover {{ background: rgba(34,211,238,0.14); }}
  details {{ background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px; margin-top: 12px; }}
  summary {{ cursor: pointer; font-weight: 600; color: var(--accent); font-size: 0.88rem; }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>Cryptographic Reproducibility Receipt</h1>
    <p class="sub">Receipt <span class="mono">{esc_id}</span> &middot; Sealed {html.escape(receipt.created_at_utc)} &middot; {PROJECT_NAME} v{VERSION}</p>
  </div>
  <div class="seal">
    <span class="seal-badge">{esc_status}</span>
    <p class="seal-quip">{esc_quip}</p>
  </div>
</header>
<main>
  <h2>1. Command &amp; Provenance</h2>
  <div class="cmd-box mono">$ {esc_cmd}</div>
  <div class="grid" id="prov-grid" style="margin-top:12px;"></div>

  <h2>2. Input &amp; Output Hash Ledger</h2>
  <table>
    <thead>
      <tr><th>Role</th><th>Artifact Path</th><th>SHA-256 Digest</th><th>Size / Shape</th><th>Numeric Summary</th><th>Status</th></tr>
    </thead>
    <tbody id="artifact-rows"></tbody>
  </table>

  <h2>3. Verification Checks</h2>
  <table>
    <thead>
      <tr><th>Check</th><th>Status</th><th>Evidence</th></tr>
    </thead>
    <tbody id="check-rows"></tbody>
  </table>

  <details>
    <summary id="pkg-summary">Locked Package Snapshot</summary>
    <div id="pkg-list" class="mono" style="margin-top:10px;display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:6px;"></div>
  </details>

  <h2>4. Copy-Paste Verification Commands</h2>
  <div id="copy-cmds"></div>
</main>
<script>
const DATA = {data_json};
const r = DATA.receipt;
const v = DATA.verification;
function esc(s) {{
  return String(s ?? '').replace(/[&<>"']/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[m]));
}}
const provCards = [
  ['Git Commit', r.git.is_repo ? `${{(r.git.commit_sha || 'none').slice(0,12)}} (${{r.git.branch || 'detached'}})` : 'Not a git repo'],
  ['Git Working Tree', r.git.dirty ? `DIRTY (${{r.git.dirty_files.length}} file(s), diff ${{(r.git.diff_hash || '').slice(0,10)}})` : 'Clean'],
  ['Declared Seed', r.execution.seed !== null && r.execution.seed !== undefined ? String(r.execution.seed) : 'Undeclared'],
  ['Execution', `Exit ${{r.execution.exit_code}} in ${{r.execution.duration_seconds}}s`],
  ['Python Runtime', `${{r.environment.python_version}} (${{r.environment.python_implementation}})`],
  ['Host OS / CPU', `${{r.environment.os_name}} ${{r.environment.machine}} (${{r.environment.cpu_count}} CPUs)`],
  ['Package Lock', `${{Object.keys(r.environment.packages || {{}}).length}} distribution(s)`],
  ['Secret Hygiene', `${{r.execution.redactions_applied}} cmd redaction(s), ${{r.environment.omitted_secret_env_count}} secret env(s) omitted`],
];
document.getElementById('prov-grid').innerHTML = provCards.map(([k, val]) =>
  `<div class="card"><div class="lbl">${{esc(k)}}</div><div class="val mono">${{esc(val)}}</div></div>`
).join('');

const diffMap = {{}};
if (v) {{
  for (const d of (v.input_diffs || [])) diffMap['input:' + d.path] = d.reason;
  for (const d of (v.output_diffs || [])) diffMap['output:' + d.path] = d.reason;
}}
function artifactStatus(a) {{
  if (!a.exists) return 'MISSING';
  const reason = diffMap[a.role + ':' + a.path];
  if (!reason) return 'EXACT';
  if (reason === 'within_tolerance') return 'WITHIN_TOLERANCE';
  if (reason.includes('missing')) return 'MISSING';
  return 'MISMATCH';
}}
function fmtSummary(ns) {{
  if (!ns || !ns.numeric_count) return '-';
  if (ns.named_metrics) {{
    const entries = Object.entries(ns.named_metrics).slice(0, 3).map(([k, val]) => `${{k}}=${{Number(val).toFixed(4)}}`);
    return `${{ns.numeric_count}} nums (${{entries.join(', ')}})`;
  }}
  return `${{ns.numeric_count}} nums`;
}}
const allArts = [...(r.inputs || []), ...(r.outputs || [])];
document.getElementById('artifact-rows').innerHTML = allArts.map(a => {{
  const st = artifactStatus(a);
  const shape = a.row_count !== null && a.row_count !== undefined ? `${{a.size_bytes}} B / ${{a.row_count}} rows` : `${{a.size_bytes}} B / ${{a.line_count ?? '-'}} lines`;
  return `<tr>
    <td><span class="pill pill-${{a.role}}">${{esc(a.role)}}</span></td>
    <td class="mono">${{esc(a.path)}}</td>
    <td class="mono" title="${{esc(a.sha256 || '')}}">${{esc((a.sha256 || 'MISSING').slice(0, 24))}}...</td>
    <td class="mono">${{esc(shape)}}</td>
    <td class="mono">${{esc(fmtSummary(a.numeric_summary))}}</td>
    <td><span class="pill pill-${{st}}">${{esc(st)}}</span></td>
  </tr>`;
}}).join('') || '<tr><td colspan="6">No artifacts declared.</td></tr>';

const checks = (v && v.checks && v.checks.length) ? v.checks : [
  {{name: 'capture', status: r.execution.exit_code === 0 ? 'PASS' : 'FAIL', detail: `Recorded exit_code=${{r.execution.exit_code}}`}}
];
document.getElementById('check-rows').innerHTML = checks.map(c =>
  `<tr><td class="mono">${{esc(c.name)}}</td><td><span class="pill pill-${{esc(c.status)}}">${{esc(c.status)}}</span></td><td>${{esc(c.detail)}}</td></tr>`
).join('');

const pkgs = Object.entries(r.environment.packages || {{}});
document.getElementById('pkg-summary').textContent = `Locked Package Snapshot (${{pkgs.length}} packages)`;
document.getElementById('pkg-list').innerHTML = pkgs.slice(0, 80).map(([k, ver]) => `<div>${{esc(k)}}==${{esc(ver)}}</div>`).join('');

const cmds = [
  ['Verify digests on disk', DATA.commands.verify_disk],
  ['Bounded rerun verification', DATA.commands.verify_rerun],
  ['Export allowlisted bundle', DATA.commands.bundle],
  ['Generate CI workflow', DATA.commands.ci],
];
document.getElementById('copy-cmds').innerHTML = cmds.map(([lbl, cmd], idx) => `
  <div class="copy-row">
    <div><div style="font-size:0.75rem;color:var(--muted);">${{esc(lbl)}}</div><div class="mono">${{esc(cmd)}}</div></div>
    <button class="copy-btn" data-cmd="${{esc(cmd)}}" id="btn-${{idx}}">Copy</button>
  </div>
`).join('');
document.querySelectorAll('.copy-btn').forEach(btn => {{
  btn.onclick = async () => {{
    try {{ await navigator.clipboard.writeText(btn.dataset.cmd); btn.textContent = 'Copied!'; }}
    catch {{ btn.textContent = 'Ready'; }}
    setTimeout(() => btn.textContent = 'Copy', 1500);
  }};
}});
</script>
</body>
</html>
"""
