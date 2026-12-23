HTTP 快取標頭實戰整理

Cache-Control 是最主要的快取標頭。max-age=秒數 代表回應在這段時間內是新鮮的，可以直接用。no-cache 常被誤會成「不要快取」，其實是可以存，但每次使用前都要先回源站驗證；真正完全不存的是 no-store，用在個資、帳務這類敏感回應。private 表示只能存在使用者的瀏覽器，CDN 這種共享快取不能存；public 則允許共享快取存。s-maxage 只對共享快取生效，而且會蓋過 max-age。

驗證機制靠兩組標頭。伺服器在回應裡帶 ETag（內容的指紋）或 Last-Modified（最後修改時間），瀏覽器下次請求時帶上 If-None-Match 或 If-Modified-Since。內容沒變的話伺服器回 304 Not Modified，不帶 body，省下傳輸量。ETag 分強弱兩種，弱 ETag 前面有 W/ 前綴，表示語意相同但位元組不一定完全一樣，例如壓縮方式不同。

前端打包常用的策略：檔名帶 hash 的靜態檔（例如 app.3f9a1c.js）內容一變檔名就變，所以可以放心設 Cache-Control: public, max-age=31536000, immutable，一年內完全不重新驗證。入口的 HTML 則設 no-cache，確保每次部署之後使用者都拿得到新的檔名。順序搞反的話，就會出現「部署了但使用者看到舊版」的抱怨。

stale-while-revalidate=60 的意思是：快取過期後的 60 秒內，先把舊內容回給使用者，同時在背景重新驗證，使用者不用等。stale-if-error 則是在源站回 5xx 錯誤時，先用舊內容頂著。這兩個指令定義在 RFC 5861，對 API 回應或首頁這種「稍微舊一點沒關係，但不能慢」的內容很好用。

Vary 標頭告訴快取：同一個網址要依照哪些請求標頭分開存。Vary: Accept-Encoding 讓 gzip 和 br 壓縮的版本分開存，這是正確用法；Vary: Cookie 則幾乎讓每個使用者都有自己一份，CDN 命中率會大跌，通常是設定錯誤。

常見的坑：Pragma: no-cache 是 HTTP/1.0 留下來的，只有放在請求裡才有意義，放在回應裡沒效果。Expires 是絕對時間，只要同時有 max-age，就以 max-age 為準。Service Worker 的 Cache Storage 和瀏覽器的 HTTP 快取是兩層不同的東西，清了一層另一層還在。另外，如果回應完全沒有快取標頭、但帶了 Last-Modified，瀏覽器可能啟用啟發式新鮮度，用（現在時間 − Last-Modified）的 10% 當作新鮮期，結果就是「明明沒設快取卻被快取」。
