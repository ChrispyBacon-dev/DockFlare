> **Translation notice:** This translated help page may be outdated. It does not yet reflect the latest DockFlare version and features, and updated translations are coming soon. Please use the English documentation for the most current information.

# 内部と外部 `cloudflared`

DockFlare は `cloudflared` エージェントを管理するために 2 つのモードで動作できます。`cloudflared` は、サーバーと Cloudflare ネットワークの間に永続接続を確立するソフトウェアです。2 つのモードの違いを理解することが、環境に合ったセットアップを選ぶポイントになります。

## 内部モード (デフォルト)

内部モードでは、DockFlare が `cloudflared` エージェントの作成と運用をすべて引き受けます。

### 仕組み
DockFlare が起動すると、次のことが自動的に行われます。
1. `cloudflare/cloudflared` イメージを実行する専用の Docker コンテナを作成します。
2. Cloudflare アカウントへ接続し、DockFlare 設定で指定されたトンネルを使うようエージェントコンテナを構成します。
3. エージェントが稼働していることを監視し、失敗した場合は再起動します。
4. Prometheus メトリクスエンドポイントの有効化など、関連設定を自動適用します。

これは、ほとんどのユーザーにとって **デフォルトで推奨される** モードです。

### 長所
* **シンプルさ:** これは「構成不要」のセットアップです。 DockFlare がすべてを処理します。
* **保証された互換性:** DockFlare は、エージェントが動作できるように構成されていることを保証します。
* **集中管理:** トンネルに関連するすべては DockFlare によって管理されます。

### 短所
* **制御の制限:** `cloudflared` エージェントの設定は、DockFlare が公開している範囲でのみ調整できます。

---

## 外部 `cloudflared` モード

外部モードでは、`cloudflared` エージェントを自分で起動・運用します。DockFlare はエージェントを作成せず、既に稼働している `cloudflared` を前提に構成を送ります。

### 仕組み
DockFlare は `cloudflared` コンテナを**作成しません**。代わりに、使用できる場所で `cloudflared` エージェントが実行されていると想定します。これは次のようなものです。
* ホスト OS 上で直接動く `cloudflared` プロセス（例: `systemd` サービス）。
* 別の `docker-compose.yml` などで自分が管理する `cloudflared` コンテナ。
* `cloudflared` エージェントは完全に別のマシン上で実行されます。

これは、既存構成が複雑だったり、特定の要件があるユーザー向けの **高度なモード** です。

### 長所
* **最大限の制御:** `cloudflared` エージェントを、そのバージョン、コマンドライン引数、ライフサイクルを含めて完全に制御できます。
* **既存のセットアップとの統合:** すでに `cloudflared` エージェントを他の目的で実行している場合に最適です。
* **分離:** DockFlare のライフサイクルを `cloudflared` エージェントのライフサイクルから分離します。

### 短所
* **複雑さ:** `cloudflared` エージェントが実行され、正しく構成され、正しいトンネルに接続されていることを確認する責任があります。
* **設定のオーバーヘッド:** この外部エージェントを使用するには、DockFlare を設定する必要があります。

### 外部モードを有効にする方法
外部モードを有効にするには、DockFlare コンテナに次の環境変数を設定する必要があります。

* `USE_EXTERNAL_CLOUDFLARED=true`: 外部モードを有効にします。
* `EXTERNAL_TUNNEL_ID`: これは、外部 `cloudflared` エージェントが使用するように構成されているトンネルの UUID に設定する必要があります。

これらの変数が設定されている場合、DockFlare は内部エージェント管理をスキップし、代わりにすべての入口ルール設定を `EXTERNAL_TUNNEL_ID` で指定されたトンネルに送信します。
