> **Translation notice:** This translated help page may be outdated. It does not yet reflect the latest DockFlare version and features, and updated translations are coming soon. Please use the English documentation for the most current information.

# メールスイート概要

DockFlare Email は、既存の DockFlare インフラストラクチャ上に構築された、完全なセルフホスト型の主権メールシステムです。クラウドベースのメールサービスの利便性と、セルフホスティングのプライバシーおよびコントロールを両立させることを目的として設計されています。

## 主権メールのコンセプト

従来、セルフホストのメールサーバーは「自宅 IP のブラックリスト登録」という問題により運用が困難でした。住宅用 IP アドレスは主要なメールプロバイダーによってブロックされることがあります。DockFlare は Cloudflare を**ステートレスな配信ネットワーク**として活用することでこの問題を解決します。

1.  **Cloudflare** が SMTP 配信、MX ルーティング、および一時的なバッファリングという重要な役割を担います。
2.  **DockFlare** がデータを所有します。メッセージ、添付ファイル、メールボックスの設定はすべて自分のハードウェア上に保存されます。

Cloudflare のインフラストラクチャ上にメールの内容が永続的に保存されることはありません。トランジット中に一時的に R2 バケットにバッファリングされ、ローカルの Mail Manager が処理した直後に削除されます。

## アーキテクチャ

システムは複数の統合されたコンポーネントで構成されています。

*   **受信フロー:** インターネット → Cloudflare Email Routing → Inbound Worker → R2 バッファ → DockFlare Mail Manager Webhook → ローカルストレージ。
*   **送信フロー:** Webmail UI → Mail Manager API → Outbound Worker → Cloudflare `send_email` → インターネット。
*   **データ主権:** すべてのメールはローカルの SQLite データベースに解析・保存され、添付ファイルはローカルのファイルシステムに保存されます。

## 送信メール – プランと制限

Cloudflare Email Sending (Beta) は、Cloudflare のプランに応じて 2 つのレベルがあります。

| 送信先 | 無料プラン | Workers 有料プラン (月額 5 ドル) |
| :--- | :--- | :--- |
| Cloudflare 確認済みアドレス (CF アカウントで確認したアドレス) | ✅ 可能 | ✅ 可能 |
| 任意の外部アドレス | ❌ 不可 | ✅ 可能 |

DockFlare は、ドメイン設定中に DKIM 署名レコードと送信サブドメイン (`mail.yourdomain.com`) を自動的に設定します。ただし、**外部への完全な送信には 2 つの追加の手動手順が必要です:**

1. **Cloudflare Workers 有料プランへのアップグレード** – Cloudflare ダッシュボードで月額 5 ドルで利用できます。
2. **CF Email Sending (Beta) の有効化** – [Cloudflare ダッシュボード → Email → Email Sending](https://dash.cloudflare.com/) にアクセスし、アカウントでこの機能を有効にしてください。

これらの手順が完了するまで、Webmail クライアントからの送信メールは Cloudflare アカウントで確認済みのメールアドレスにのみ配信されます。DockFlare のメール管理ページのドメインステータスバッジは、DKIM が設定済みかどうか (`Sending: Active`) または未設定かどうか (`Sending: Pending`) を反映します。

## 主な機能

*   **マルチドメイン対応:** Cloudflare で管理しているドメインの数だけメールをホストできます。
*   **エッジでのクォータ適用:** メールボックスが満杯の場合、Cloudflare Workers がサーバーに届く前に SMTP レベル (5.2.2) でメールを拒否し、帯域幅を節約します。
*   **全文検索:** SQLite FTS5 を使用して全メールを高速で検索できます。
*   **プライバシー優先:** すべての API インタラクションに EdDSA JWT 認証を使用。HTML メールコンテンツはレンダリング前にサニタイズされ、XSS およびトラッキングピクセルを防止します。
*   **PWA ウェブメール:** スマートフォンやデスクトップにインストールできる、モダンでモバイル対応のウェブメールクライアント。
*   **プッシュ通知:** Web Push (VAPID) を通じて新着メールをリアルタイムで通知します。
*   **耐障害性:** サーバーがオフラインになった場合でも、Cloudflare R2 が受信メールをバッファリングし、5 分ごとに自動的に配信を再試行します。
