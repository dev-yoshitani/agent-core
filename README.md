# Agent Core (v0.3)

[![Verify](https://github.com/dev-yoshitani/agent-core/actions/workflows/verify.yml/badge.svg)](https://github.com/dev-yoshitani/agent-core/actions/workflows/verify.yml)

**[ブラウザで試す](https://dev-yoshitani.github.io/agent-core/)**：推敲前と推敲後の文章を入れると、変わった数値や消えた引用がその場で分かります。

A lightweight foundation for AI skill management, writing workflows, review, and quality checks.

複数のドメインスキルで共通利用する **スキル管理（Skill Registry）**・**共通文章品質検査（Quality Gate）**・**執筆／レビュー共通資産（`writing/`：旧 `writing-workflow-core` を統合）** を単一リポジトリで提供するローカル基盤です。

- 依存パッケージは Python 3.11+ 標準ライブラリと `pytest`（開発・テスト用）のみ。
- **機械検査は補助であり保証ではありません。** `text.fact_preservation` で指摘がなくても「機械検査で欠落・変更は検出されなかった」と扱い、意味や事実が変わっていないことを保証するものではありません。構造安全性・技術的妥当性・学術的正誤は各専門スキルと本人の確認が必須です。
- v0.3 の文章品質検査は UTF-8（BOM 可）の Markdown / テキスト（`.md`, `.markdown`, `.txt`, `.text`）および **Word（`.docx`）** に対応します。`.pdf` 等の未対応形式は理由付き `skip`（必須検査なら全体 `PARTIAL` / exit 3）、壊れた `.docx` は `ERROR`（exit 2）となり、無検査で `PASS` にはなりません。
- **破壊的厳格化（v0.3）**：プロファイル TOML 内に重複する `[[check]] id` がある場合、エラー（`ProfileError` / exit 2）として即座に拒否します。
- **プロファイルの指定（v0.3.1）**：標準名（`scholarship` など、拡張子なし）は常に同梱プロファイルを使い、作業フォルダに同名のファイルがあっても読みません。自作のプロファイルはパス（`./my-profile.toml` など）で指定します。パスで指定したファイルが無ければエラー（`ProfileError` / exit 2）にします。
- **外部オーバーレイ指定（v0.3）**：`doctor` および `skills` サブコマンドで `--registry <path>`（環境変数 `AGENT_CORE_REGISTRY`）および `--lock <path>` を指定でき、非公開・個人用のスキル登録を公開版リポジトリから分離できます。

## コマンド一覧と使用例

`python -m agent_core <command>`（パッケージをインストールしている場合は `agent-core <command>`）で実行します。

```bash
# ヘルプ
python -m agent_core --help

# 環境診断（ローカル設定なし・リポジトリ内のみ）
python -m agent_core doctor --repo-only
python -m agent_core doctor --repo-only --json

# 環境診断（ローカル設定・ソース・lock コミットを含む全体確認）
python -m agent_core doctor

# スキル一覧・状態確認
python -m agent_core skills list
python -m agent_core skills status
python -m agent_core skills status example-writing-skill

# 採用コミットを registry.lock.toml に固定（未コミット変更があれば拒否）
python -m agent_core skills lock example-writing-skill
python -m agent_core skills lock <name> --allow-dirty

# 非公開・個人用のスキル登録を外部ファイルから読み込む（AGENT_CORE_REGISTRY でも指定可）
python -m agent_core skills list --registry <path/to/registry.toml>
python -m agent_core skills lock <name> --registry <path/to/registry.toml> --lock <path/to/registry.lock.toml>

# スキル同期（既定は dry-run。--apply は copy 方式のみバックアップ付きで実行）
python -m agent_core skills sync
python -m agent_core skills sync <name> --target claude --apply

# 直近のバックアップへ復元（copy 方式）
python -m agent_core skills rollback <name> --target claude

# プロファイルを使った一括品質検査（--before / --after 省略時は fact_preservation が skip → PARTIAL）
python -m agent_core check --profile lab-report draft_after.md --before draft_before.md --after draft_after.md
python -m agent_core check --profile scholarship draft_after.md --before draft_before.md --after draft_after.md --json
python -m agent_core check --profile structural-review draft_after.md --before draft_before.md --after draft_after.md

# 推敲前後の事実保持検査だけを単体実行（.md / .txt / .docx の組み合わせに対応）
python -m agent_core check fact --before draft_before.md --after draft_after.md
python -m agent_core check fact --before draft_before.docx --after draft_after.docx --json

# リポジトリ全体の自動検証（compileall → pytest → doctor --repo-only → 設定形式検証）
python tools/verify.py
python tools/verify.py --json
python tools/verify.py --scope ci
```

## 公開 API（`agent_core.api`）とスキルからの利用

ドメインスキルから Agent Core を呼ぶ唯一の入口は `agent_core.api` です（`0.x` の間は後方互換を維持）。通常インストール（wheel）または editable インストールの双方に対応しています（`profiles/`, `rules/`, `writing/` は wheel にも同梱されます）。

```bash
# 通常インストール（wheel）
python -m pip install .

# 開発用 editable インストール
python -m pip install -e .
```

```python
from pathlib import Path
from agent_core import __version__, api

# プロファイル一括検査（options でプロファイル設定を上書き可能）
report = api.run_profile(
    "scholarship",
    [Path("draft.md")],
    options={"text.fact_preservation": {"required": False}},
)

# 推敲前後の事実保持検査を単体実行
fact_report = api.run_fact(
    Path("before.docx"),
    Path("after.docx"),
    options={
        "escalation_checks": True,
        "escalation_error_codes": [
            "causal_hedge",
            "measurement_temporal",
            "conditional_change",
            "policy_tense",
            "project_tense",
        ],
    },
)

payload = fact_report.to_json()  # schema_version, verdict, exit_code, results
```

- Agent Core が未導入または `0.2` 未満の環境では、スキル側の検査は古い実装へフォールバックせず終了コード `2` と導入案内を出して停止します。

## Word（`.docx`）の読み取りと位置表示

`agent_core.documents.load_text` が標準ライブラリ（`zipfile`・`xml.etree`）のみで `.docx` を Markdown に近いテキストへ変換し、既存の `text.style`・`text.fact_preservation` へそのまま渡します（書式検査は行いません）。

| Word の要素 | 変換後の扱い |
|---|---|
| 見出しスタイル（Heading 1〜6、日本語「見出し 1」等） | `#` 〜 `######` の見出し行 |
| 本文段落 | 1 段落 = 1 行（タブ・改行は半角空白 1 つ、空段落は除外） |
| 箇条書き（番号・記号付き） | `- ` 付きの行（リズム検査から除外） |
| 表 | 1 セル = 1 行の `\| セル \|`（位置は「表 T 行 R 列 C」） |
| 図表キャプション（「図N」「表N」で始まる段落） | そのまま 1 行（既存のキャプション除外を適用） |
| 数式（OMML） | `〔数式〕` に置換（中身は検査しない） |
| 目次（TOC フィールド・`w:fldSimple`・目次スタイル・TOC 用 `w:sdt`） | 含めない |
| ヘッダー・フッター・脚注・文末脚注・コメント・テキストボックス・変更履歴の削除部分（`w:del` / `w:moveFrom`） | 含めない |
| 表紙（最初の見出しより前の段落） | 20 段落以下なら除外。見出しなし・21 段落以上・本文空の場合は全文検査へ自動フォールバック |

- **指摘の位置（`location` と `line`）**：`.docx` に対する指摘には `Finding.location`（「段落 N」「表 T 行 R 列 C」）が付与され、`line` には変換後テキストの行番号が入ります。人向け出力では行番号と併記されます（例：`file.docx:12 / 段落 5`。`.md` / `.txt` では `location` は `None`）。
- 壊れた ZIP や `word/document.xml` 欠落などの読めない `.docx` は、検査ステータス `error`（全体判定 `ERROR` / exit 2）になります。
- **実 Word 保存ファイルの検証状況**：自動テストは標準ライブラリ `zipfile` で動的生成した `.docx` 構造検体で検証しており、実 Microsoft Word 保存ファイルでの実機動作確認は未実施です。レイアウト・書式・数式内部・ヘッダー/フッター・脚注・テキストボックスは検査対象外です。

## CI（GitHub Actions）

- ワークフロー：`.github/workflows/verify.yml`（`main` への push および pull request で実行）
- 実行マトリクス：`windows-latest`（Python 3.14）と `ubuntu-latest`（Python 3.11）の 2 本
- CI では既存リポジトリや `.work/` を必要とするローカル専用パリティテスト（`tests/parity`・`tests/migration`）を必須から外す `python tools/verify.py --scope ci` を実行し、出力に「パリティ：CI では未実施（ローカル専用）」を表示します。
- **ローカルの完了判定は必ず `python tools/verify.py`（`--scope full`）を使います。** CI の PASS をローカルの PASS の代わりにはしません。

### 全体検査で使う旧版の準備（メンテナー向け）

現行の奨学金スキルは Agent Core を呼ぶため、旧版との比較には移行前のスクリプトを使います。信頼できる保存済みの作業用コピーを次の場所に用意してください。いずれも Git の管理対象外です。

- `.work/parity/scholarship-writing-workflow/` に移行前の `draft_audit.py` を含む旧版を置きます。
- `.work/parity/lab-report-workflow/` には `updates/` に v1.16.1 と v2.0.0 の両方を含む版を置きます。
- 移行テストには、別途 `.work/scholarship-writing-workflow/` で移行前の `main` を保持し、移行直後の版をチェックアウトします。共通辞書の検査には `WRITING_CORE_DIR` または `SKILL_SRC_ROOT` 配下の `writing-workflow-core` を使います。

`.work/parity/` があるとき、文体・事実・DOCX の比較はその中のスクリプトだけを使います。不足があれば検査をスキップし、ほかに失敗がなければ全体判定は `PARTIAL` になります。このディレクトリがないときは従来どおり、ローカル設定、環境変数の順で `SKILL_SRC_ROOT` を探します。

## ローカル設定（`~/.agent-core/config.toml`）

リポジトリには個人の絶対パスを入れず、`~/.agent-core/config.toml`（環境変数 `AGENT_CORE_CONFIG` または `AGENT_CORE_HOME` で上書き可）で変数と導入先を指定します。

```toml
[vars]
SKILL_SRC_ROOT = "~/workspace/skills"

[targets]
claude = "~/.claude/skills"
codex = "~/.codex/skills"
antigravity = "~/.gemini/config/skills"  # 空欄 "" にすると同期対象から外して警告
```

## 執筆・レビュー共通資産（`writing/`）とライセンス

- 旧 `writing-workflow-core` の資産（`review-core`・`adapters/`・`manifest/versions.json`・`scripts/`・`vendor/{tsuzuri,yomiyasu}`・`words/flag-patterns.common.txt`・軽量自走実行テンプレート）を `writing/` 配下に統合しています（移行手順は `docs/migration-from-wwc.md`）。
- `writing/words/flag-patterns.common.txt` は `agent_core/checks/rules/common_style.toml` の `[[yomiyasu_export]]` から決定論的に導出され、CI で一致検証されます。
- 本体ライセンスは MIT License（`LICENSE`）、第三者帰属表示は `docs/THIRD_PARTY_NOTICES.md` を参照してください。

## 同梱プロファイルとスキル管理方式

### 同梱プロファイル

| プロファイル | 想定用途 | 追加ルール・主な設定 |
|---|---|---|
| `lab-report`（`profiles/lab-report.toml`） | 実験レポート | `rules/lab_report_style.toml`、`strict_refs = true` |
| `scholarship`（`profiles/scholarship.toml`） | 奨学金申請書・小論文 | `rules/scholarship_style.toml`、`escalation_checks = true`、`escalation_error_codes`（旧 FAIL 5 項目）、`ai_note_check = true`、`exclude_sections = ["生成AI"]` |
| `structural-review`（`profiles/structural-review.toml`） | 構造設計審査書 | 共通ルールのみ |

### スキル管理方式

- 公開リポジトリの `registry.toml` / `registry.lock.toml` は最小の公開サンプル（`example-writing-skill` の 1 件）です。
  この例は手元のスキルを参照します。利用する際は、外部の registry ファイルに例をコピーし、`source` と `skill_dir` を手元の配置に合わせてください。
- 非公開・外部ドメインのスキルは、リポジトリ外の registry ファイルを `--registry <path>`（または環境変数 `AGENT_CORE_REGISTRY`）、lock ファイルを `--lock <path>` で指定して登録・固定します。公開リポジトリに個人用のスキル登録を追加しないでください。
- 導入方式は `copy`（バックアップ付きで同期）・`installer`（案内のみ）・`manual`（案内のみ）の 3 種類です。`installer` / `manual` 方式のスキルは、`skills sync` を実行してもファイルを書き換えず、lock 済みコミットと案内手順だけを表示します。
- 採用バージョン・コミット・内容ハッシュの正本は、使用している registry に対応する `registry.lock.toml` です。
- **保守方針（2026-12）**：`skills` サブコマンド（登録・固定・同期・復元）は現状の機能のまま凍結し、新しい機能は追加しません。複数の AI ツールへの配布は、正本の 1 か所へのリンク（Windows ではジャンクション）で行う運用を推奨します。今後の開発は、文章品質検査（`text.style`・`text.fact_preservation`）と DOCX 読み取りに絞ります。

## 終了コード（全コマンド共通、`tools/verify.py` も同じ）

| コード | 全体判定 | 意味 |
|---:|---|---|
| 0 | `PASS` | 必要な検査がすべて実施され、すべて成功 |
| 1 | `FAIL` | 検査で不合格がある |
| 2 | `ERROR` | 設定不備・実行環境などの問題で検査自体が正しく動かなかった |
| 3 | `PARTIAL` | 不合格はないが、必要な検査の一部が未実施（skip・対象なし） |

優先順位は `ERROR > FAIL > PARTIAL > PASS` です。`PARTIAL` は `PASS`（完了）として扱いません。
