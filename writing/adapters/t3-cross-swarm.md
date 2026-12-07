# T3 Code 環境アダプタ（`/cross-swarm` 異種モデル分担）

本アダプタは、`review-core` の抽象ロール契約を **T3 Code の Labs Cross-Model Swarm（`/cross-swarm`）** へ割り当てるための環境固有手順である（従来の実験レポート専用 `lab-report-cross-swarm` をドメイン非依存へ汎用化）。

## 1. 起動条件と開始文

- 新規作成・大規模改訂・独立検算の並列化が必要なときのみ、T3 Code で Cross-Model Swarm を有効化して `/cross-swarm` を送信する。軽微な局所修正や単純確認は通常スレッドで単独実行する。
- Swarm の MCP ツールが利用できない場合やワーカーが応答停止・2回連続失敗した場合は、無限待ちせず計画書と検証ログに理由・未実施範囲を記録し、単独で進められる作業を終えて「暫定版／独立検証未実施」と明示報告する。

## 2. MCP 分担手順

1. **計画固定**：Coordinator（Author）が対象ドメインの専門スキルと `review-core` を読み込み、目的・完了条件・安全境界・分担表を固定する。
2. **タスク割当**：`swarm_update_task` と `swarm_post_message` で担当範囲・対象資料パス（ページ/行/セル）・設問ID・条件・返答形式を明示する。独立再計算の初回は元データ・式・条件だけを渡し、既存値を先に見せない。
3. **読み取り専用境界**：ワーカーは入力資料・元データ・草稿・計画書を読み取り専用とし、成果物と共有記録の更新は Coordinator だけが行う。
4. **独立確認**：`swarm_request_review` で Verifier に現在版成果物の独立確認を依頼する。選ばれたプロバイダー・モデルは実行実績（Members）から記録し、事前仮定しない。
5. **完了ゲート**：Swarm の PASS に加え、対象ドメインの最終機械検査（`run_checks.py --stage final` / `draft_audit.py` + `validate_artifacts.py` 等）が現在版で合格していることをすべて確認する。
