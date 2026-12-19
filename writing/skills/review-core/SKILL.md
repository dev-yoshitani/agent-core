---
name: review-core
description: 奨学金・実験レポートなどの専門スキルから参照される共通レビュー規約（抽象ロール、盲検評価、tsuzuri非汚染実行、AI感除去の共通層）。専門スキルの手順から読むための参照文書で、単独では呼び出さない。
---

# review-core（共通レビュー規約・抽象ロール契約）

本スキルは、専門ドメインスキル（`lab-report-preflight`、`japanese-scholarship-writing` 等）から共通参照される **環境非依存のレビュー規約** である。

特定のモデル名（例：GPT系・Gemini系の具体名）やアプリ固有の起動コマンド（`/swarm`、`/cross-swarm`、`.codex/agents/*.toml` 等）には依存しない。環境固有の実行方法は `agent-core/writing/adapters/` の該当アダプタを参照する。

---

## 1. 抽象ロール契約

| 抽象ロール | 編集権限 | 責務と境界 |
| :--- | :--- | :--- |
| **Author（作成・反映役）** | 読み書き可（唯一の編集権） | 原稿・台帳・`roundtrip-log.md` を更新し、指摘の採否を根拠付きで判定・反映・再検証する。 |
| **Reviewer（独立査読役）** | **読み取り専用** | 盲検パケット（`REVIEW_CONTEXT.json` + `HANDOFF.md`）と原資料から観点別に構造化指摘を返す。原稿・入力資料・設定を一切編集しない。 |
| **Verifier（独立検証役）** | **読み取り専用** | 他担当の結論を読む前に独立再計算・原典再照合を行い、数値矛盾・確度昇格・引用ズレを検出する。再委譲しない。 |

- 主担当とするAI環境は専門スキルに固定せず、案件開始時のアダプタ選択に委ねる。
- 同時編集を禁止し、作成役と査読役が同じ `.md` / `.docx` を同時に書き換えない。

---

## 2. 共通レビュー骨格（Core-1〜Core-6＋ドメイン拡張スロット）

各専門ワークフローは、以下の共通骨格にドメイン固有観点（例：実験レポートの独立再計算・単位・図表・PDF目視、奨学金の最新共通素材DB境界・文字数計数）を差し込んで運用する。

| 共通フェーズ | 確認内容 | 編集可否 |
| :--- | :--- | :--- |
| **Core-1: 要件・境界** | 設問・小問・提出条件・表記/情報境界への適合、未読資料・不足の確認 | 読み取り専用 |
| **Domain-Slot（任意）** | 専門ドメイン固有の独立検証（例：数値・図表・技術計算の独立再計算） | 読み取り専用 |
| **Core-2: 論証・考察** | 設問への直接回答、一般論への後退防止、根拠と断定の限界、比較の公平性 | 読み取り専用 |
| **Core-3: 一次資料・引用** | 原典照合、著者・版・年・ページ一致、未確認/書誌確認済みの区別、孫引き区別 | 読み取り専用 |
| **Core-4: 構造検査（`tsuzuri`）** | 段落接続・章間整合・論旨の飛び・cold-read 負荷（[tsuzuri-isolated.md](references/tsuzuri-isolated.md) 厳守） | 読み取り専用 |
| **Core-5: 表現・AI感（`yomiyasu`）** | AI目線・防衛的AI語・不要装飾の除去、逆戻り禁止（[anti-ai-style-core.md](references/anti-ai-style-core.md) 厳守） | 読み取り専用 |
| **Core-6: 統合・反映・最終確認** | 指摘統合、採否ログ記録、採用分反映、機械監査・書式・最終確認 | 反映後に最終確認 |

---

## 3. 詳細リファレンス

- 盲検原則・SHA-256・標準指摘形式・採否ログ・収束・正直なフォールバック：[references/review-protocol.md](references/review-protocol.md)
- AI目線・防衛的AI語・逆戻り禁止・`yomiyasu` 連携共通規約：[references/anti-ai-style-core.md](references/anti-ai-style-core.md)
- `tsuzuri` 非汚染実行手順：[references/tsuzuri-isolated.md](references/tsuzuri-isolated.md)
