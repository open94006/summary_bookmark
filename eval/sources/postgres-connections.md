PostgreSQL 連線數爆掉的排查筆記

症狀通常是應用程式突然大量報錯 FATAL: sorry, too many clients already，對應的 SQLSTATE 是 53300（too_many_connections）。另一個長得很像的訊息是 FATAL: remaining connection slots are reserved for non-replication superuser connections，意思是一般帳號的名額已經用完，只剩下保留給超級使用者的 superuser_reserved_connections，預設保留 3 條，讓管理員在出事時還登得進去。

max_connections 預設是 100，屬於 postmaster 層級的參數，改完一定要重新啟動資料庫才會生效，reload 沒有用。每一條連線在伺服器上都是一個獨立的 backend process，各自會吃 work_mem、temp_buffers 這些記憶體，所以不能把上限無限調高。實務上常見的經驗值是 CPU 核心數的幾倍就夠了，連線再多只是讓大家搶 CPU、互相等鎖，吞吐量反而下降。

先看現況：SELECT state, count(*) FROM pg_stat_activity GROUP BY state; 可以看出 active、idle、idle in transaction 各有多少條。大量的 idle in transaction 幾乎都是程式開了交易卻沒有 commit 或 rollback，例如例外處理漏掉了。從 9.6 開始可以設定 idle_in_transaction_session_timeout 自動斷掉這種連線；PostgreSQL 14 又多了 idle_session_timeout，連沒有交易的閒置連線也能斷。

根本解法是連線池。應用程式端有 HikariCP、SQLAlchemy 的 pool_size 加 max_overflow 這類設定；資料庫前面還可以再放一層 PgBouncer。PgBouncer 有三種模式：session、transaction、statement。transaction 模式最省連線，交易一結束就把後端連線還回池子，但代價是不能用 session 層級的功能，例如 SET、LISTEN/NOTIFY、session 層級的 advisory lock。早期它也不支援 prepared statement，PgBouncer 1.21 之後才能用 max_prepared_statements 開啟 protocol 層級的支援。

Serverless 環境特別容易爆，像 Lambda 或 Cloud Run，每個實例都自己開一個連線池，實例數一自動擴展，總連線數就跟著乘上去。估算方式很簡單：總連線數 = 實例數上限 × 每個實例的 pool_size。所以在 Cloud Run 上通常要把 pool_size 壓到很小，或者一定要在前面放 PgBouncer。

緊急處理的小抄：用 SELECT pg_terminate_backend(pid) 踢掉特定連線；ALTER ROLE app CONNECTION LIMIT 20 可以限制單一帳號最多開幾條，避免一個失控的服務把整台資料庫的名額吃光。
