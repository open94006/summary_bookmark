Redis 記憶體上限與淘汰策略

Redis 把所有資料放在記憶體裡，所以一定要設 maxmemory。沒設的話，在 64 位元系統上 Redis 會一直吃到作業系統的 OOM killer 出手，整個行程直接被砍掉。設了上限之後，寫入超過上限時 Redis 會依照 maxmemory-policy 決定怎麼辦。

預設的策略是 noeviction：不淘汰任何資料，超過上限的寫入命令直接回錯誤 OOM command not allowed when used memory > 'maxmemory'。讀取仍然正常，所以這個錯誤常常只在寫入路徑出現，很容易被誤以為是程式的問題。當快取用的話，通常改成 allkeys-lru（所有 key 裡淘汰最久沒用的）或 allkeys-lfu（淘汰使用頻率最低的，Redis 4.0 加入）。volatile-lru、volatile-ttl 這些 volatile 開頭的策略只會淘汰有設 TTL 的 key，如果沒有任何 key 有 TTL，行為就跟 noeviction 一樣。

Redis 的 LRU 不是精確的 LRU，而是抽樣：每次隨機挑 maxmemory-samples 個 key（預設 5），淘汰其中最舊的。把它調到 10 會更接近真正的 LRU，代價是多一點 CPU。

看記憶體狀況用 INFO memory。used_memory 是 Redis 自己配置的量，used_memory_rss 是作業系統看到的實際佔用。mem_fragmentation_ratio = used_memory_rss / used_memory，明顯大於 1.5 代表碎片很多；Redis 4.0 起可以開 activedefrag yes 在背景整理。小於 1 則代表有部分資料被換到 swap，延遲會暴增。

找出吃記憶體的大 key：redis-cli --bigkeys 會掃描整個資料庫，列出每種型別最大的 key；MEMORY USAGE key 可以查單一 key 實際用了多少位元組。千萬不要在正式環境下 KEYS *，它會阻塞整個單執行緒的 Redis，要列舉請用 SCAN 搭配 cursor 分批進行。

持久化也會影響記憶體。BGSAVE 和 AOF rewrite 都會 fork 一個子行程，靠 copy-on-write 共用記憶體，但寫入量大的時候被修改的頁面會被複製，尖峰時記憶體可能接近兩倍。Linux 上要設 vm.overcommit_memory = 1，否則 fork 可能失敗，日誌裡會出現 Can't save in background: fork: Cannot allocate memory。
