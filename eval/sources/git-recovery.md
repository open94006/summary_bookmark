Git 救援指令與常見錯誤訊息

reflog 是最重要的救命工具。HEAD 每移動一次都會記錄在 reflog 裡，就算 reset 錯了、分支被刪了，執行 git reflog 都還找得到原本的 commit，再用 git reset --hard HEAD@{2} 回到兩步之前，或用 git branch rescue <sha> 把它掛回一個分支。要注意 reflog 只存在本機，不會跟著 push；預設保留 90 天（gc.reflogExpire），已經不可達的紀錄則是 30 天（gc.reflogExpireUnreachable）。

fatal: refusing to merge unrelated histories 這個錯誤代表兩邊的歷史沒有共同祖先。最常見的情境是在 GitHub 建 repo 時勾了「新增 README」，本機又自己 git init 了一份，pull 的時候就會被擋下來。Git 2.9 之後預設拒絕這種合併，確定要合的話加上 --allow-unrelated-histories。

rebase 遇到衝突時，先把檔案改好，git add 標記為已解決，再執行 git rebase --continue；想整個放棄就用 git rebase --abort，會回到 rebase 開始前的狀態。如果同樣的衝突一直重複出現，可以開啟 git rerere（reuse recorded resolution），讓 Git 記住你上次怎麼解，下次自動套用。

已經 push 出去的錯誤 commit，最安全的做法是 git revert，它會產生一個反向的新 commit，不改動別人已經拉下來的歷史。真的非改公開歷史不可時，用 git push --force-with-lease 取代 --force：它會先確認遠端分支還是你上次 fetch 時看到的樣子，如果同事在這之間推了新東西，就會拒絕覆蓋。

detached HEAD 是指 HEAD 沒有指向任何分支，通常發生在 checkout 某個 sha 或 tag 之後。在這個狀態下做的 commit 不屬於任何分支，一切換走就變成孤兒，只能靠 reflog 找回來。想保留的話，馬上用 git switch -c new-branch 開一個分支接住。

error: Your local changes to the following files would be overwritten by checkout 表示工作目錄還有沒提交的修改，切分支會蓋掉它們。先用 git stash push -m "wip" 暫存起來，切過去之後再 git stash pop 拿回來；git stash list 可以看目前存了哪些。

不小心把大檔案或密碼 commit 進去，光是再 commit 一次刪除是沒用的，它還留在歷史裡。官方現在推薦用 git filter-repo 取代舊的 filter-branch 來改寫歷史，或者用 BFG Repo-Cleaner。改寫完要強制推送，所有協作者都必須重新 clone；如果是密碼外洩，最重要的是馬上撤銷那把金鑰。
