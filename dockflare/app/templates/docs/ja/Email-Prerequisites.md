> **Translation notice:** This translated help page may be outdated. It does not yet reflect the latest DockFlare version and features, and updated translations are coming soon. Please use the English documentation for the most current information.

# メールの前提条件とセットアップ

メールスイートを有効にする前に、ご利用の環境と Cloudflare アカウントが適切に設定されていることを確認してください。

## Cloudflare の要件

1.  **ドメイン管理:** お使いのドメインが Cloudflare 上でアクティブになっている必要があります。
2.  **Email Routing（受信）:** Cloudflare Email Routing は無料プランを含むすべてのプランで利用できます。DockFlare は必要な MX、SPF、DMARC レコードを自動的に設定します。
3.  **Email Sending（送信）:** Cloudflare Email Sending は現在ベータ版です。DockFlare は DKIM 署名レコードと送信サブドメインを自動的に設定します。ただし、外部アドレスへの送信には以下が必要です:
    - **Cloudflare Workers 有料プラン**（月額 5 ドル）。
    - Cloudflare ダッシュボードの **Email → Email Sending** にて **CF Email Sending (Beta)** を手動で有効化。
    - これらの手順を完了しない限り、送信メールは Cloudflare アカウントの確認済みアドレスのみに制限されます。
4.  **R2 ストレージ:** Cloudflare ダッシュボードで R2 が有効化されている必要があります。R2 には 10 GB の無料枠が含まれていますが、アクティブ化には支払い方法の登録が必要な場合があります。

## API トークンの権限

メールスイートは、既存の DockFlare API トークンに追加の権限が必要です。**ユーザープロファイル > API トークン** で更新し、以下の権限を追加してください。

| スコープ | 具体的な権限 | アクセスレベル | 目的 |
| :--- | :--- | :--- | :--- |
| **アカウント** | **Workers Scripts** | **編集** | インバウンド/アウトバウンドワーカーのデプロイ |
| **アカウント** | **Workers KV Storage** | **編集** | エッジでのリアルタイムクォータ適用 |
| **アカウント** | **R2 Storage** | **編集** | トランジットバケットの作成と管理 |
| **アカウント** | **Access: Apps and Policies** | **編集** | Webmail が Cloudflare Access で保護されている場合に、受信メール webhook パス用のバイパスを作成 |
| **ゾーン** | **Email Routing** | **編集** | ルーティングの有効化とルール管理 |
| **ゾーン** | **DNS** | **編集** | MX、SPF、DMARC、DKIM レコードの作成 |

> **セキュリティに関する注意:** このトークンの「アカウントリソース」と「ゾーンリソース」を、DockFlare で使用する予定の特定のアカウントとドメインのみに制限することを強く推奨します。

## システム要件

*   **DockFlare:** v3.1.0 以降。
*   **Docker:** v20.10+。
*   **Docker Compose:** v2.20+ (`profiles` サポートに必要)。
*   **ストレージ:** すべてのメールデータベースと添付ファイルを保存する `mail_data` ボリュームのために、ホストマシン上に十分なディスク容量があることを確認してください。
