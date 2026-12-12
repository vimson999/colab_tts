from __future__ import annotations

import argparse
import json
import tomllib
from pathlib import Path

from .colab import run_job
from .core import pack_private_assets, prepare_job, read_manifest, restore_private_assets
from .drive import DriveStore, create_root
from .profiles import build_qwen_profiles
from .release import export_qwen_release
from .voices import render_voice_library


ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    parser = argparse.ArgumentParser(prog="tts-colab")
    sub = parser.add_subparsers(dest="action", required=True)
    prepare = sub.add_parser("prepare", help="生成两款模型共用的测试任务包")
    prepare.add_argument("--text", type=Path, required=True)
    prepare.add_argument("--voice", type=Path, required=True)
    reference = prepare.add_mutually_exclusive_group(required=True)
    reference.add_argument("--reference-text")
    reference.add_argument("--reference-text-file", type=Path)
    run = sub.add_parser("run", help="在独立 Colab 会话中运行模型并记录 CU 成本")
    run.add_argument("--job", type=Path, required=True)
    run.add_argument("--model", choices=["qwen", "index"], required=True)
    run.add_argument("--gpu", choices=["T4", "L4", "A100"], default=None)
    run.add_argument("--resume-from", type=Path, help="上次运行的 result.zip，续跑缺失片段")
    inspect = sub.add_parser("inspect", help="查看任务包清单")
    inspect.add_argument("job", type=Path)
    review = sub.add_parser("review", help="人工验收后补充合格时长与实际现金支出")
    review.add_argument("run_id")
    review.add_argument("--accepted-minutes", type=float, required=True)
    review.add_argument("--cash-paid-cny", type=float)
    report = sub.add_parser("report", help="按模型汇总已验收运行的 CU 成本")
    profiles = sub.add_parser("profiles", help="一次构建并沉淀所有缺失的 Qwen 音色提示")
    profiles.add_subparsers(dest="profiles_action", required=True).add_parser("build")
    release = sub.add_parser("export-release", help="导出经校验的 Qwen 音色发布包")
    release.add_argument("--voices", nargs="+", required=True)
    release.add_argument("--release-id", required=True)
    release.add_argument("--status", choices=["testing", "ready"], default="testing")
    release.add_argument("--output", type=Path, required=True)
    voices = sub.add_parser("voices", help="生成本机单页音色库")
    voices.add_argument("--open", action="store_true", help="在默认浏览器打开")
    drive = sub.add_parser("drive", help="在不同 Mac 与 Google Drive 间同步私有文件")
    drive_sub = drive.add_subparsers(dest="drive_action", required=True)
    drive_sub.add_parser("init", help="创建或查找项目根文件夹，打印 folder ID")
    put = drive_sub.add_parser("put")
    put.add_argument("local", type=Path)
    put.add_argument("remote", help="相对 tts_workspace 的路径")
    get = drive_sub.add_parser("get")
    get.add_argument("remote", help="相对 tts_workspace 的路径")
    get.add_argument("local", type=Path)
    push_run = drive_sub.add_parser("push-run", help="同步某次运行的日志、结果和台账")
    push_run.add_argument("run_id")
    drive_sub.add_parser("push-assets", help="打包并同步私有参考素材和音色提示")
    drive_sub.add_parser("pull-assets", help="在新宿主机恢复私有参考素材和音色提示")
    args = parser.parse_args()
    if args.action == "prepare":
        ref_text = (args.reference_text_file.read_text(encoding="utf-8")
                    if args.reference_text_file else args.reference_text)
        package = prepare_job(args.text, args.voice, ref_text, ROOT / ".cache" / "jobs")
        print(package)
    elif args.action == "inspect":
        print(json.dumps(read_manifest(args.job), ensure_ascii=False, indent=2))
    elif args.action == "review":
        ledger = ROOT / "ledger" / "runs" / f"{args.run_id}.json"
        if not ledger.is_file():
            parser.error(f"找不到 {ledger}")
        record = json.loads(ledger.read_text())
        if record.get("status") not in ("generated_pending_review", "accepted", "rejected"):
            parser.error("只有已生成音频的运行可以验收")
        generated = record.get("generated_audio_minutes")
        if args.accepted_minutes < 0 or (generated is not None and args.accepted_minutes > generated + 0.01):
            parser.error("合格音频分钟数必须在 0 与生成音频分钟数之间")
        if args.cash_paid_cny is not None and args.cash_paid_cny < 0:
            parser.error("现金支出不能为负数")
        record["audio_minutes_accepted"] = args.accepted_minutes
        record["status"] = "accepted" if args.accepted_minutes > 0 else "rejected"
        if args.cash_paid_cny is not None:
            record["cash_paid_cny"] = args.cash_paid_cny
        if args.accepted_minutes and record.get("cu_used_observed") is not None:
            record["cu_per_accepted_audio_minute"] = round(record["cu_used_observed"] / args.accepted_minutes, 4)
        ledger.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        print(ledger)
    elif args.action == "report":
        totals: dict[str, dict[str, float]] = {}
        for path in sorted((ROOT / "ledger" / "runs").glob("*.json")):
            record = json.loads(path.read_text())
            minutes = record.get("audio_minutes_accepted") or 0
            cu = record.get("cu_used_observed")
            if cu is None:
                continue
            entry = totals.setdefault(record["model"], {"runs": 0, "minutes": 0.0, "cu": 0.0})
            entry["runs"] += 1
            entry["minutes"] += minutes
            entry["cu"] += cu
        for model, entry in totals.items():
            ratio = f"{entry['cu']/entry['minutes']:.3f} CU/合格分钟" if entry["minutes"] else "尚无合格音频"
            print(f"{model}: {entry['runs']:.0f} 次，{entry['minutes']:.2f} 合格分钟，"
                  f"{entry['cu']:.2f} CU（含失败运行），{ratio}")
        if not totals:
            print("暂无已验收且有 CU 数据的运行")
    else:
        config_path = ROOT / "config.toml"
        if not config_path.exists():
            parser.error("请先将 config.example.toml 复制为 config.toml")
        with config_path.open("rb") as handle:
            config = tomllib.load(handle)
        if args.action == "export-release":
            print(export_qwen_release(ROOT, config, args.voices, args.release_id, args.output, args.status))
            return
        if args.action == "profiles":
            result = build_qwen_profiles(ROOT, config)
            print(result if result else "所有 Qwen 音色提示已存在且校验通过")
            return
        if args.action == "voices":
            page = render_voice_library(ROOT, config)
            print(page)
            if args.open:
                import webbrowser
                webbrowser.open(page.resolve().as_uri())
            return
        if args.action == "drive":
            client_secret = Path(config["drive"]["client_secret"]).expanduser()
            token = Path(config["drive"]["token"]).expanduser()
            if args.drive_action == "init":
                print(create_root(client_secret, token, config["workspace"]["drive_root"]))
                return
            root_id = config["workspace"].get("drive_folder_id")
            if not root_id:
                parser.error("先运行 drive init，并将输出的 folder ID 填入 config.toml")
            store = DriveStore(client_secret, token, root_id)
            if args.drive_action == "put":
                print(store.upload(args.local, args.remote))
            elif args.drive_action == "get":
                print(store.download(args.remote, args.local))
            elif args.drive_action == "push-assets":
                archive = pack_private_assets(ROOT / "assets" / "private",
                                              ROOT / ".cache" / "exports" / "private_assets.zip")
                print(store.upload(archive, "assets/private_assets.zip"))
            elif args.drive_action == "pull-assets":
                archive = store.download("assets/private_assets.zip",
                                         ROOT / ".cache" / "exports" / "private_assets.zip")
                restore_private_assets(archive, ROOT / "assets" / "private")
                print(ROOT / "assets" / "private" / "manifest.json")
            else:
                run_dir = ROOT / "runs" / args.run_id
                ledger_file = ROOT / "ledger" / "runs" / f"{args.run_id}.json"
                if not ledger_file.is_file():
                    parser.error(f"找不到 {ledger_file}")
                for path in [ledger_file, *run_dir.glob("*")]:
                    remote = (f"ledger/runs/{path.name}" if path == ledger_file
                              else f"runs/{args.run_id}/{path.name}")
                    print(remote, store.upload(path, remote))
            return
        gpu = args.gpu or config["models"][args.model].get("preferred_gpu") or config["colab"]["preferred_gpu"]
        print(run_job(ROOT, config, args.job, args.model, gpu, args.resume_from))
