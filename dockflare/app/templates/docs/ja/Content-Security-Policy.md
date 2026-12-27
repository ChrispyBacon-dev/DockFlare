> **Translation notice:** This translation is out of date. Refreshed translations covering the latest DockFlare features are still to come. For accurate, current guidance, please refer to the English help pages.

# コンテンツ セキュリティ ポリシー (CSP)

## コンテンツ セキュリティ ポリシーとは何ですか?

コンテンツ セキュリティ ポリシー（CSP）は、クロスサイトスクリプティング（XSS）やデータインジェクションなどの攻撃を防ぐための Web セキュリティ標準です。どのコンテンツソース（スクリプト、スタイル、画像など）を信頼し、ページに読み込んでよいかをブラウザへ指示します。

## DockFlare の CSP

DockFlare アプリケーション自体には管理画面があります。これを保護するため、DockFlare は管理画面に対して厳格な CSP を適用しています。

これは、DockFlare ダッシュボード利用時に管理者をブラウザ起因の潜在的な脆弱性から守るための、重要な内部セキュリティ機能です。

## CSP の範囲

DockFlare の CSP は **DockFlare の管理画面自体にのみ適用されます**。

Cloudflare Tunnel 経由で自分のアプリケーションにプロキシされるトラフィックに対して、DockFlare が CSP ヘッダーを追加/変更することは**ありません**。自分のアプリに CSP を適用したい場合は、アプリ側で設定してください（例: Web サーバーやアプリケーションコードで `Content-Security-Policy` ヘッダーを設定）。

## 構成

DockFlare の CSP はセキュリティの重要要素であり、**ユーザーが構成することはできません**。管理画面が正しく動作する範囲で、可能な限り制限を厳しくするよう設計されています。

コンテンツ セキュリティ ポリシーが一般的にどのように機能するかについて詳しく知りたい場合は、[CSP に関する MDN Web ドキュメント](https://developer.mozilla.org/en-US/docs/Web/HTTP/CSP) が優れたリソースです。
