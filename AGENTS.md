# agent-core 開発規約

- 目的は「スキル運用の手間を減らすこと」。Agent Core を大きくすること自体を目的にしない。
- 変更後は必ず `python tools/verify.py` を実行する。PASS 以外（PARTIAL / FAIL / ERROR）を完了扱いにしない。
  GitHub Actions は `python tools/verify.py --scope ci`（ローカル専用のパリティ・移行テストを除外）を実行するが、
  CI の PASS をローカルの `--scope full` の PASS の代わりにはしない。
- 実装の前にテストを書き、修正前に失敗することを確認する（TDD）。
- テストデータは架空のものだけを使う。実名・学籍番号・実験データ・申請書類などの実データを入れない。
- 外部スキル（既存リポジトリ）を使う検証は、`.work/` の作業用クローンまたは一時ディレクトリで隔離して行う。
  本物の既存リポジトリや実導入先には書き込まず、インストーラも実行しない。
- DOCX のテストデータはテスト内で標準ライブラリ `zipfile` を使って組み立てる。バイナリのフィクスチャを置かない。
- スキルが使う入口は `agent_core.api` だけ。0.x の間は後方互換を守る。
- 依存は Python 標準ライブラリ + pytest（開発・テスト用）のみ。
- 移植性：`pathlib` を使う。Windows 絶対パスや個人のローカルパスを書かない。`encoding="utf-8"` を明示する。
  BAT / PowerShell を必須にしない。個人の設定は `~/.agent-core/config.toml` や環境変数で外から与える。
- 共通ルールに入れるのは「どの用途でも同じ判断になる規則」だけ。判断が分かれるものは `warning` にし、
  「より厳しい方」を選ばない。
- 機械検査で「事実が保持された」とは書かない。「欠落・変更は検出されなかった」と書く。
- `writing/vendor/` 配下の第三者資産は上流の内容と版を保つ。更新時は `writing/manifest/versions.json` と
  `docs/THIRD_PARTY_NOTICES.md` を合わせて更新する。
