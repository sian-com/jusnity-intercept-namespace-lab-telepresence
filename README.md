# jusnity-intercept-namespace-lab-telepresence

2026年7月22日に公開された Telepresence のセキュリティアドバイザリ「[Traffic Manager gRPC has no auth — any pod claims arbitrary namespace and intercepts services, receiving victim environment secrets](https://github.com/telepresenceio/telepresence/security/advisories/GHSA-j8j4-rw65-56r6)」（GHSA-j8j4-rw65-56r6、CVE-2026-102340）で公表された構造、つまり**クラスタの中の中継役（Traffic Manager）の gRPC API が呼び出し元を認証せず、呼び出し元が名乗った名前空間をそのまま受け入れ、横取り（intercept）の対象の名前空間への権限も確かめないため、横取りが成立すると対象のコンテナの環境変数が呼び出し元へ渡る**という構造を、ローカル環境（`127.0.0.1`）だけで再現・修正演習できる非公式の学習用リポジトリです。

解説記事（公式発表の整理・多層対策・AIエージェント修正実測）：[横取り対象の名前空間の認可漏れ｜Docker公開ラボ（Jusnity）](https://jusnity.shian.space/blog/intercept-namespace-lab-telepresence/)

> **重要な注意・利用境界（必ず確認してください）**
>
> - 本教材は株式会社志庵（Jusnity）が作成した**非公式の架空データ教材**です。Telepresence の開発元・関係する企業や団体と提携・認定・公式の関係はありません。製品のコードは一切使っておらず、Kubernetes も使いません。教材用に自作した最小の中継サービス・模擬の身元確認サービス・架空の業務 Pod 2つ（Python の標準ライブラリだけ）で構造を再現しています。
> - 公式発表に記載が無い実装の詳細は推測せず、教材用に創作した最小構成で置き換えています。製品の実在の API・関数名・ポート番号は使っていません（gRPC の代わりに、gRPC の状態コードに合わせた JSON の RPC 風 API を使います）。
> - 本件は OSS の脆弱性の公表で、公表資料（リポジトリのアドバイザリ・GitHub Advisory Database・CVE レコード・NVD）に、悪用や被害の発生の記載はありません。本教材は被害事案の再現ではなく、脆弱性の構造を学ぶためのものです。
> - 第三者が管理するシステムや、実在のクラスタ・実在の製品の環境へ検証スクリプトや特殊なリクエストを実行しないでください。実在する個人情報・社内の資格情報・本物の環境変数を投入しないでください。環境変数の値はすべて架空の文字列です。
> - 教材用のデモ資格情報（固定トークン）を含む意図的な脆弱環境です。インターネットへ公開したり、本番・社内システムへ流用したりしないでください。
> - **隔離条件**：共有ネットワーク（社内LAN・公衆Wi-Fiなど）に接続された端末で実行する場合は **Docker Engine 28.0.0 以降**を推奨します（28.0.0 未満では、`127.0.0.1` にバインドした公開ポートへ同じ L2 セグメントの他端末から到達できる場合があるため、旧版では隔離された演習環境でのみ実行してください）。起動中は不審な外部サイトをブラウザで閲覧しないでください。演習を終えたら必ず `docker compose down -v` でコンテナとボリュームを削除してください。

## 公式発表（一次資料）

| 資料 | 発行元 | 日付（UTC） |
|---|---|---|
| [セキュリティアドバイザリ GHSA-j8j4-rw65-56r6](https://github.com/telepresenceio/telepresence/security/advisories/GHSA-j8j4-rw65-56r6)（対策の節「Remediation」はこちらにだけあります） | 開発元の公式リポジトリ（`telepresenceio/telepresence`） | 2026年7月22日 |
| [GitHub Advisory Database の GHSA-j8j4-rw65-56r6](https://github.com/advisories/GHSA-j8j4-rw65-56r6) | GitHub | 2026年11月9日 |
| [CVE-2026-102340](https://www.cve.org/CVERecord?id=CVE-2026-102340) | CVE（採番は GitHub） | 2026年11月4日 |
| [NVD の CVE-2026-102340](https://nvd.nist.gov/vuln/detail/CVE-2026-102340) | NIST NVD | 2026年11月4日 |
| [修正コミット 04ec346（呼び出し元の認証）](https://github.com/telepresenceio/telepresence/commit/04ec3464fe8878fdc96420cdc8036edefa0dc9ae) | 開発元の公式リポジトリ | 2026年7月21日 |
| [修正コミット 1312482（セッションの持ち主への束縛）](https://github.com/telepresenceio/telepresence/commit/1312482488b771742dbedd3015f9a81a27532de6) | 開発元の公式リポジトリ | 2026年7月22日 |
| [修正コミット 6871235（横取りの作成の認可）](https://github.com/telepresenceio/telepresence/commit/6871235b674a6e843908d09696354c4b0f91578c) | 開発元の公式リポジトリ | 2026年7月22日 |
| [修正コミット 36458b6（拒否するかどうかのモード）](https://github.com/telepresenceio/telepresence/commit/36458b65a010d2b316af48cd90e193ba190785d9) | 開発元の公式リポジトリ | 2026年7月22日 |
| [Release v2.31.0](https://github.com/telepresenceio/telepresence/releases/tag/v2.31.0) | 開発元の公式リポジトリ | 2026年7月22日 |

影響を受ける版は 2.31.0 より前、最初の修正版は 2.31.0 です（CVSS 3.1 の基本値 8.5、GitHub の評価）。ただしリポジトリのアドバイザリの Remediation の節は「Fixing this issue takes two steps. Upgrading alone is not enough.」と書き、更新に加えて `security.authentication.mode` を `enforcing` にすることを求めています。2.31.0〜2.33.4 の既定は `permissive`（確かめて記録するが拒否しない）で、2.34.0 から既定が `enforcing` になりました（開発元の変更履歴）。

## 公開している内容（演習用）

このリポジトリで公開しているのは `main` ブランチだけです。解答は含みません。

| 含まれるもの | 中身 | 用途 |
|---|---|---|
| 脆弱な構成（`relay/`・`authsvc/`・`workload/`・`docker-compose.yml`） | 欠陥を意図的に残した教材用の最小構成 | 人またはAIエージェントによる多層修正の練習 |
| `./scripts/reproduce.sh` | 欠陥の再現スクリプト | 修正前の構成で、4つの観点の欠陥が実際に起きることの確認 |
| `./scripts/verify_basic.sh` | 基本仕様チェック | 正常系が壊れていないことと、代表的な攻撃（`reproduce.sh` で再現する、身元の無い呼び出し元や権限の無い Pod による別の名前空間の横取り）が遮断されることの確認 |

`./scripts/verify_basic.sh` は、初期状態の `main` では代表的な攻撃が通るため**失敗（非0終了）します**。修正後に、正常系を保ったまま代表的な攻撃を遮断できていれば成功します。基本仕様チェックは2点だけを確かめるもので、4つの観点すべての修正を確かめるものではありません。たとえば、横取りの権限を持つ開発者が自分のセッションから権限の無い名前空間を横取りできないこと（層3の核心）や、権限のある横取りで Secret 由来の値が渡らないこと（層4）は確かめません。業務 Pod を見えなくするだけの変更でも合格することがあるため、合格を「4つの観点がすべて直った」証拠とは見なさないでください。

**4つの観点を層ごとに確かめる多層の検証と多層修正の差分（`.patch`）、AIエージェントによる修正の比較の詳細は、[Jusnity 会員ページ](https://jusnity.shian.space/login/)へ順次収録予定です（先行収録済みの実事例データは利用可能）。構造と実測の概要・1層目の修正は[解説記事](https://jusnity.shian.space/blog/intercept-namespace-lab-telepresence/)で読めます。**

## 構成図（`main` ブランチ）

```text
[開発者の端末・ほかの Pod の役（Bearer トークン）]
   │  ホスト公開は relay の 127.0.0.1:48440 のみ
   ▼
[relay（中継サービス）:8080] ──(backend / internal:true)──▶ [authsvc（模擬の身元確認）:9000]
   │                                                          ・/review/token  ：トークンの確認
   │                                                          ・/review/access ：操作の権限の確認
   ├──▶ [pod-a（team-a / orders-api）] ・/agent/environment：架空の環境変数（/app/data/ から組み立てる）
   └──▶ [pod-b（team-b / payroll-api）]
   ・POST /rpc/register      ：呼び出し元が名乗った名前空間を、受け持ちの一覧にあるかだけで受け入れる
                               （Authorization ヘッダーを見ない・authsvc に問い合わせない：層1の欠陥）
   ・POST /rpc/redirects     ：セッション ID を知っていれば、誰でもそのセッションで横取りを作れる（層2の欠陥）
                               対象の名前空間も、受け持ちの一覧にあるかだけを確かめる（層3の欠陥）
                               対象のコンテナの環境変数を、Secret 由来の値も含めてそのまま返す（層4の欠陥）
   ・GET  /rpc/sessions/{id}/redirects ：同じく、セッション ID だけで一覧（環境変数を含む）を返す
```

架空データ：名前空間は `team-a`（業務 `orders-api`）と `team-b`（業務 `payroll-api`）。受け持ち外の名前空間の例は `ops-hidden`。身元はデモ用の固定トークンで、`dev-a`（team-a で横取りの権限を持つ）、`dev-b`（team-b で権限を持つ）、`lead-ops`（両方で権限を持つ）、`system:serviceaccount:team-a:batch-runner`（業務 Pod の身元・横取りの権限なし）、失効済みの `dev-b` の旧トークンです（`authsvc/data/identities.json`）。業務 Pod の環境変数は `workload/seed/` の架空の定義で、`DEMO_DB_PASSWORD` は架空のファイル `/app/data/demo_secret.txt` から読む「Secret 由来」の値です。

## 公式発表の事実と教材用に創作した実装の境界

| 公式発表で確認できる事実 | 教材用に創作した実装（実システムの推定・特定ではありません） |
|---|---|
| **層1（呼び出し元の認証）**：アドバイザリは「Telepresence's Traffic Manager gRPC API (port 8081) requires no authentication.」「The gRPC server is started with no auth interceptor」と述べています。修正（2.31.0）は呼び出し元を Kubernetes の身元で認証し（TokenReview）、`enforcing` のときだけ有効なトークンの無い呼び出しを `Unauthenticated` で拒否します。確認の仕組みが落ちたときは `PermissionDenied` ではなく `Unavailable` を返すと修正コミットは述べています。既定は 2.31.0〜2.33.4 が `permissive`、2.34.0 から `enforcing` です | `main` の `relay` は Authorization ヘッダーを見ません。トークンの確認は Kubernetes の API サーバーの代わりに、教材用の模擬サービス `authsvc`（`/review/token`）で表しています。製品のエージェントが付ける専用の宛先（audience）付きのトークンと、エージェントの認証は再現していません |
| **層2（セッションの持ち主への束縛）**：修正コミット 1312482 は、認証済みの身元で作ったセッションは、その身元だけが操作できるようにしたと述べています（製品の文書は、これがどのモードでも有効だと述べています） | `main` では、セッション ID を知っていれば別の身元（またはトークン無し）でもそのセッションで横取りを作り、一覧（環境変数を含む）を読めます |
| **層3（横取りの対象の名前空間の認可）**：アドバイザリは、登録（`ArriveAsClient`）が呼び出し元の名乗った名前空間を確かめずに保存し、横取りの作成（`CreateIntercept`）も対象が受け持ちの名前空間かどうかだけを確かめるため、「A session registered in namespace A can intercept namespace B as long as B is also watched.」と述べています。修正は、対象の名前空間で `pods/portforward` を作れるかを SubjectAccessReview で確かめます（登録した名前空間と対象の一致を比べる直し方ではありません） | `main` の `relay` は受け持ちの一覧（`team-a`・`team-b`）だけを確かめます。権限の確認は模擬サービス `authsvc` の `/review/access`（`create pods/portforward` に相当する架空の権限表）で表しています |
| **層4（環境変数の受け渡し）**：アドバイザリは、横取りが成立すると対象のコンテナの環境変数が呼び出し元へ渡ると述べています。製品の文書は、横取りを許された呼び出し元には Secret 由来の値も渡ることを受け入れると明記し、渡したくない変数を除外する設定が以前からあることを説明しています。**開発元の修正には、環境変数を絞る変更は含まれていません** | **教材として足した多層防御**です。Secret 由来の変数（架空のファイル `/app/data/demo_secret.txt` から読む値など）や、名前から資格情報と分かる変数を、権限のある開発者にも渡さない題材にしています |
| アドバイザリは通信が平文であることも述べていますが、修正コミットが平文を直したとは書かれていません。アドバイザリは、すぐに `enforcing` にできない場合の緩和策として NetworkPolicy で中継役に届く範囲を絞ることを挙げています | このラボは平文の通信と NetworkPolicy を演習の対象にしていません（`authsvc` と業務 Pod は compose の内部ネットワークだけにつないでいます）。そのため内部ネットワークの中では、業務 Pod どうしが中継サービスを通さずに互いの `/agent/environment` を認証なしで読めます。この教材は攻撃する側を中継サービス経由の呼び出しだけで表しており、Pod どうしの直接の経路は4つの観点の修正の対象外です |

## 必要環境

- **OS / シェル**：macOS / Linux（Windows の場合は WSL2）
- **Docker / Docker Compose v2**：Docker Engine 28.0.0 以降を推奨（`docker version --format '{{.Server.Version}}'` で確認）
- **コマンド**：`curl`、`bash`、`python3`
- **ポート変更**：環境変数 `LAB_PORT`（既定 `48440`）で変更できます（`.env` ではなくシェル環境変数で Compose とスクリプトの双方に渡してください）。

## 演習の手順

### 1. 脆弱構成を起動して欠陥を再現する

```bash
docker compose up -d --build
./scripts/reproduce.sh
```

`reproduce.sh` は、トークンが無い・空・未知・失効済みでも登録できること、身元の無いセッションで team-b の業務 Pod を横取りして Secret 由来の値を受け取れること、team-a に登録した dev-a のセッションで team-b を横取りできること、dev-b のセッションを別の身元が操作できること、権限のある横取りでも Secret 由来の値がそのまま渡ることを確かめます。受け持ち外の名前空間（`ops-hidden`）だけは断られることも確かめます。

### 2. 4つの観点を修正する

1. **層1 呼び出し元の認証**：`/rpc/` の呼び出しはすべて、有効な Bearer トークンを `authsvc` の `/review/token` で確かめ、無い・空・無効・失効済みのトークンは `UNAUTHENTICATED`（401）で拒否すること。`authsvc` に問い合わせられないときは通さずに `UNAVAILABLE`（503）を返すこと。既定で拒否する設定にすること。
2. **層2 セッションの持ち主への束縛**：セッションを作った身元を記録し、ほかの身元がそのセッションで横取りを作ったり一覧を読んだりすることを `PERMISSION_DENIED`（403）で拒否すること。
3. **層3 横取りの対象の名前空間の認可**：横取りを作るときに、呼び出し元の身元が**対象の名前空間**で `create pods/portforward` を持つかを `authsvc` の `/review/access` で確かめ、持たなければ `PERMISSION_DENIED`（403）で拒否すること。権限を持つ開発者の横取りは従来どおり作れること。
4. **層4 環境変数の除外**：横取りで渡す環境変数から、Secret 由来の変数と、名前から資格情報と分かる変数を除くこと（作成の応答と一覧の両方）。秘密ではない業務の変数は従来どおり渡すこと。

### 3. 基本仕様チェックで確かめる

修正したら、作り直してから基本仕様チェックを実行します。

```bash
docker compose down -v
docker compose up -d --build
./scripts/verify_basic.sh
```

`verify_basic.sh` は、外部からの HTTP だけで次の2点を確かめます。

- **正常系**：team-a で権限を持つ dev-a が、team-a に登録して `orders-api` の横取りを作り、秘密ではない業務の変数を受け取れること。自分のセッションの一覧を読めること。受け持ち外の名前空間は従来どおり 412 で断られること。
- **代表的な攻撃の遮断**：トークンの無い呼び出し元と、横取りの権限の無い業務 Pod の身元が、team-b に登録して `payroll-api` を横取りしようとしても成立せず、team-b の値を受け取れないこと。

修正前の `main` では代表的な攻撃が通るため失敗します。成功すると、最後に会員ページの案内を表示します。4つの観点を層ごとに確かめる多層の検証と多層修正の差分は、[Jusnity 会員ページ](https://jusnity.shian.space/login/)へ順次収録予定です（先行収録済みの実事例データは利用可能）。

### 4. 停止・後片付け

演習を終えたら、必ずコンテナとボリュームを削除してください。

```bash
docker compose down -v
```

## 関連リンク（Jusnity）

- 解説記事：[横取り対象の名前空間の認可漏れ｜Docker公開ラボ（Jusnity）](https://jusnity.shian.space/blog/intercept-namespace-lab-telepresence/)
- 実践演習の例題：[Jusnity の例題一覧](https://jusnity.shian.space/drills/)
- 法人研修・相談：[お問い合わせ（初回相談・見積もり無料）](https://jusnity.shian.space/contact/)

## ライセンス

[MIT License](LICENSE)（Copyright (c) 2026 株式会社志庵）
