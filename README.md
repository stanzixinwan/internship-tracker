# Internship Tracker（每日自动扫描 + 写入 Google Sheet）

GitHub Actions 每天扫描以下来源，按现有关键词和日期规则发现岗位，再去重写入 Google Sheet。

- [SimplifyJobs Summer 2027](https://github.com/SimplifyJobs/Summer2027-Internships)
- [Vansh Summer 2027](https://github.com/vanshb03/Summer2027-Internships)
- [SpeedyApply SWE](https://github.com/speedyapply/2027-SWE-College-Jobs) 和 [SpeedyApply AI](https://github.com/speedyapply/2027-AI-College-Jobs) 的美国实习列表

脚本按规范化的公司 + `Job ID`（同时读已有的独立 ID 列）以及去掉跟踪参数的链接去重；缺少 ID 时才用公司、标题和地点辅助匹配。它同时比对主表、可选的 `已移除岗位` 归档表及同一轮新岗位，避免重新加入已移除岗位。已知不同 ID 的同名岗位不合并。新行追加后整表按真实 `Date Posted`、`Date Found` 降序排列，未知日期在末尾，状态和备注随整行移动。

`Date Posted` 仅表示经核实的雇主发布日期：脚本未访问雇主时留空；README 相对年龄推算值仅保存在 `Notes`，不冒充发布日期。`Date Found` 记录北京时间的本次首次发现日期，使用原生日期格式；历史日期保留并规范格式。能识别的雇主职位 ID 写到 `Job ID`，来源写到 `Source`。

每日 LLM 任务可用 `Link` 打开雇主 JD，复核实习季、学历、工作授权和 sponsorship。`Notes` 中的 `Source tag` 来自上游列表，可作为复核线索。脚本只向 Vansh 的短链服务读取跳转目标。

---

## 目录结构

`.github/workflows/` 必须在仓库根目录下：

```
your-repo/
├── config.py
├── fetch_internships.py
├── posting_identity.py
├── requirements.txt
└── .github/
    └── workflows/
        └── daily-scan.yml
```

---

## 配置步骤

### 1. 创建 Google Cloud 服务账号（Service Account）

1. 打开 [Google Cloud Console](https://console.cloud.google.com/)，新建一个项目（或用已有的）。
2. 左侧菜单找到 **APIs & Services → Library**，搜索 **Google Sheets API**，点击启用。
3. 左侧菜单 **APIs & Services → Credentials → Create Credentials → Service Account**，
   随便起个名字（比如 `internship-bot`），一路下一步创建完成。
4. 创建完成后点进这个服务账号，进入 **Keys** 标签页 → **Add Key → Create new key → JSON**，
   会下载一个 `.json` 文件，**这个文件后面要整个复制进 GitHub Secrets，先保存好**。
5. 记下服务账号的邮箱地址（形如 `internship-bot@你的项目.iam.gserviceaccount.com`），
   在服务账号详情页顶部能看到。

### 2. 把 Google Sheet 分享给这个服务账号

打开你的 Google Sheet →右上角 **共享（Share）** → 粘贴上一步的服务账号邮箱 → 权限选
**编辑者（Editor）** → 发送。这一步不做，脚本会因为没有写入权限而报错。

### 3. 在 GitHub 仓库里配置 Secrets

新建一个 GitHub 仓库，把上面这些文件放进去，然后：
**Settings → Secrets and variables → Actions → New repository secret**，依次添加：

| Secret 名称 | 值 |
|---|---|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | 把第 1 步下载的 `.json` 文件**全部内容**粘贴进来 |
| `SHEET_ID` | 你的表格 ID，即表格链接中 `/d/` 和 `/edit` 之间的那一串，例如 `1UiNZXJDNL-mZybGwLSwhMAtTCkgqrtkFp6w_zsdrlwI` |
| `SHEET_TAB`（可选） | 要写入的工作表（tab）名称，不填默认是 `Sheet1` |
| `SHEET_ARCHIVE_TAB`（可选环境变量） | 可选归档表，不填默认是 `已移除岗位`；不存在时跳过 |

### 4. 手动跑一次测试

去仓库的 **Actions** 标签页 → 左侧选择 **Daily Internship Scan** → 右侧 **Run workflow** 按钮手动触发一次，
跑完看看日志有没有报错，再去 Google Sheet 里确认有没有写入新行。

### 5. 确认没问题后，就交给每天的定时任务了

`daily-scan.yml` 里默认设置的是每天 UTC 13:00（约北京时间 21:00）自动跑一次，
想改时间就改这一行里的 cron 表达式（cron 时间永远是 UTC，不是你本地时区）：

```yaml
- cron: "0 13 * * *"
```

---

## 想调整筛选逻辑？

打开 `config.py`：

- **`KEYWORDS`**：关键词列表，决定哪些岗位算匹配，按你的方向随便加减
  （比如想收窄到纯机器人方向，可以去掉 `"ai"` `"machine learning"` 这些太宽泛的词）。
- **`EXCLUDE_ROLE_KEYWORDS`**：标题里出现这些词就丢掉，默认排除嵌入式（`embedded`）。
- **`EXCLUDE_COOP`**：默认 `True`，丢掉 co-op / Intern/Co-op。改成 `False` 就不过滤。
- **`EXCLUDE_COMPANIES`**：按公司名整词排除。
- **`EXCLUDE_LOCATIONS`**：按地点排除，默认丢掉只在 UK 或 Canada 的岗位。同时写了美国地点的会保留。
- **`MAX_AGE_DAYS`**：只保留发布在多少天以内的岗位，默认 2 天，改成 `None` 就是不限制。
- **`SHEET_HEADERS`**：写入列名。脚本按现有表头定位，缺少的列会加到右侧。
- **`SOURCES`**：扫描来源名称、README 地址和解析格式。

---

## 排查问题

- **Action 跑失败，提示 `Missing GOOGLE_SERVICE_ACCOUNT_JSON`**：Secret 没配对，检查名字拼写和是否粘贴了完整 JSON。
- **提示权限不足 / 403**：Google Sheet 没有分享给服务账号邮箱，回到第 2 步检查。
- **表格里一行没写进去，但日志显示 `Found N postings`**：可能是 `SHEET_TAB` 名字和你表格里实际的 tab 名对不上。
- **某个来源扫描失败**：日志会记录来源和错误，脚本继续扫描其余来源。所有来源都失败时，本轮任务报错。

## 离线测试

安装依赖后运行 `python -m unittest discover -v`。测试使用模拟 Sheet，不读取服务账号凭据，也不写入真实表格。每日扫描执行写入前自动运行这些测试。
