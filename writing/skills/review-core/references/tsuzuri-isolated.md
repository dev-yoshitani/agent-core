# `tsuzuri` 非汚染実行プロトコル（Isolated Execution）

`tsuzuri` は既定のまま実行するとワークスペースの `.gitignore` やホームディレクトリ配下のレコード登録を更新する場合がある。
そのため、構造検査・cold-read 査読で `tsuzuri` を実行する際は、すべてのワークフローで以下の非汚染実行手順を厳守する。

## 1. スキル解決

`agent-core/writing/scripts/skill_resolver.py` の探索規約（環境変数 `TSUZURI_DIR` → ワークスペース正規版 → グローバル正規版）に従い、`manifest/versions.json` の正規版（LaTeX テンプレート収録版）を使用する。

## 2. 一時フォルダでの実行手順（PowerShell 例）

```powershell
$tmp = Join-Path $env:TEMP ("tsuzuri-run-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
Copy-Item "<target_draft.md>" (Join-Path $tmp "draft.md")
$env:TSUZURI_NO_GITIGNORE = "1"
$env:TSUZURI_REGISTRY = Join-Path $tmp "records.json"
python -B -X utf8 "<tsuzuri_dir>\scripts\tsuzuri.py" init (Join-Path $tmp "draft.md")
# 以降は <tsuzuri_dir>/SKILL.md（および references/read-review.md・revise.md・cold-read.md）に従い
# 一時フォルダ内の draft.md.tsuzuri に対して load / review / cold 等を実行する
```

## 3. 後処理と役割分離

- 実行終了後は一時フォルダ `$tmp` を削除し、ワークスペースの `.gitignore` および元原稿が変更されていないことを確認する。
- `tsuzuri` の出力は**構造・段落接続・読解負荷の欠陥整理**に使い、言い回し・AI感の推敲（`yomiyasu`）と混ぜない。
- LaTeX や数式を含む文書では、`tsuzuri/references/templates/論文（LaTeX）.md` の記法方針を参照する。
