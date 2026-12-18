Nginx 反向代理的 502、504 與 upstream 設定

502 Bad Gateway 代表 Nginx 連得到 upstream 但拿到無效的回應，或者根本連不上。錯誤日誌裡常見的是 connect() failed (111: Connection refused) while connecting to upstream，表示後端服務沒在跑或埠號寫錯；如果是 upstream prematurely closed connection while reading response header from upstream，則是後端處理到一半自己斷線，常見原因是後端行程崩潰或被重啟。

504 Gateway Timeout 是 Nginx 等太久放棄了。相關的設定有三個：proxy_connect_timeout（建立連線的等待時間，不能超過 75 秒）、proxy_send_timeout、proxy_read_timeout，後兩個預設都是 60 秒。日誌會寫 upstream timed out (110: Connection timed out) while reading response header from upstream。產生報表、匯出檔案這類慢請求，應該只針對那個 location 調高 proxy_read_timeout，而不是全站一起拉長。

另一個常被忽略的錯誤是 413 Request Entity Too Large：上傳檔案超過 client_max_body_size，預設只有 1m。這個限制在 Nginx 這一層就擋下來了，後端完全收不到請求，所以在應用程式的日誌裡找不到任何紀錄。

upstream 區塊可以設定多台後端做負載平衡，預設是 round-robin，也可以用 least_conn 或 ip_hash。max_fails=3 fail_timeout=30s 表示 30 秒內失敗 3 次就暫時把那台移出名單 30 秒。搭配 keepalive 32 可以讓 Nginx 和後端之間重用連線，但要同時設定 proxy_http_version 1.1 和 proxy_set_header Connection ""，否則每個請求還是會開一條新連線。

Nginx 本身也能當快取：proxy_cache_path 定義快取存放位置與 keys_zone，location 裡用 proxy_cache 開啟。proxy_cache_valid 200 10m 讓成功回應快取 10 分鐘；proxy_cache_use_stale error timeout updating 讓後端出錯或正在更新時先回舊內容，效果和 HTTP 的 stale-if-error 類似。回應標頭加上 add_header X-Cache-Status $upstream_cache_status 可以看到 HIT、MISS、EXPIRED，除錯時非常方便。

最後，代理之後後端看到的來源 IP 都會變成 Nginx 自己。要記得 proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for 和 proxy_set_header X-Real-IP $remote_addr，後端框架也要設定信任這個代理，否則登入紀錄和限流都會以為所有人來自同一個 IP。
