# 电子书看板（中图法分类）

把 NAS / 本地电脑上按《中国图书馆分类法》整理的电子书文件夹，做成一个**看板 + 管理系统**：
目录树随本地文件夹自动跟随、多库独立管理、多维度浏览、变更可确认可回滚。

- 后端：Python 3.12 + FastAPI + SQLite（无其他外部服务依赖）
- 前端：原生 HTML/CSS/JS（无框架、无 CDN 依赖，离线可用）
- 部署：Docker（推荐，NAS 直接跑）或直接 `uvicorn` 启动

---

## 一、它能做什么

| 能力 | 说明 |
|---|---|
| 多书库 | 每个书库独立目录树、独立解析规则；顶栏手动切换，不做跨库合并视图 |
| 目录随动 | 目录树完全沿用各库真实子文件夹层级；本地改目录后同步即可跟随 |
| 变更分级 | 指纹精确匹配的改名/移动自动应用；相似、同名、多候选、跨库的一律进「变更中心」待确认 |
| 变更中心 | 按批次查看、批量确认、忽略、撤销（回滚）；每条变更都带匹配依据与置信度 |
| 多维浏览 | 目录 / 格式 / 作者 / 标签 / 出版社 / 年份 / 状态七种维度 + 全文关键字搜索 + 排序 + 网格/列表视图 |
| 数据看板 | 顶层分类分布、格式分布、作者/出版社 TOP、出版年份、标签、目录结构体检、同步健康度 |
| 整理建议 | 散落未分类文件、待补全元数据、仅文件名解析、已丢失图书、重复内容（同指纹） |
| 元数据 | 本地种子数据 + 在线抓取（Google Books → Open Library，带缓存）；也可在详情抽屉里手工编辑 |
| 安全 | 只读扫描，绝不修改、移动、删除你的任何电子书文件；删除只标记「已丢失」，数据保留 |

---

## 二、目录结构

```
ebook-board/
├── backend/app/          后端
│   ├── config.py         配置与环境变量
│   ├── db.py             SQLite 表结构
│   ├── fingerprint.py    文件/目录指纹、类号识别
│   ├── scanner.py        目录扫描（吸收库级规则）
│   ├── meta.py           元数据解析与在线抓取
│   ├── sync.py           同步引擎（变更识别 / 分级 / 应用 / 回滚）
│   └── main.py           FastAPI 接口与静态文件挂载
├── frontend/             前端（index.html / styles.css / app.js）
├── data/
│   ├── libraries.yml     书库清单与库级规则（部署时改这个）
│   ├── seed_metadata.json 演示用种子元数据（真实部署可删）
│   └── library.db        索引库（自动生成，可删后重建）
├── docker/               Dockerfile + docker-compose.yml
├── scripts/
│   ├── start.sh          直接启动
│   ├── gen_sample_library.py  生成演示书库（中图法三级目录 + 示例书）
│   ├── demo_changes.py   模拟一次整批目录整理（演示随动用）
│   └── build_snapshot.py 把运行中的系统打包成单文件只读快照
├── docs/                 部署手册、使用手册
├── sample-library/       演示书库（3 个库，83 个占位文件；含二进制 EPUB，仓库不入库，由脚本生成）
└── dist/                 静态快照产物（不入库，可由 build_snapshot.py 重建）
```

`data/library.db` 为索引库，自动生成、不入库，删掉后重新同步即可重建。

---

## 三、快速开始

### Docker（推荐）

```bash
cd clc-ebook-board
# 按实际路径改 docker/docker-compose.yml 里的 volumes 与 data/libraries.yml
docker compose -f docker/docker-compose.yml up -d
# 打开 http://<NAS 地址>:8090
```

### 直接运行

```bash
pip install -r backend/requirements.txt
scripts/start.sh            # 默认 0.0.0.0:8090
PORT=9000 scripts/start.sh  # 换端口
```

### 跑演示数据

演示书库含二进制占位文件，仓库不入库，一条命令生成（会先清空 `sample-library/`，并写出 `data/seed_metadata.json`）：

```bash
python3 scripts/gen_sample_library.py   # 生成 3 个演示库 + 种子元数据
scripts/start.sh
# 浏览器点「立即同步」→ 再执行下面这句看目录随动：
python3 scripts/demo_changes.py            # 模拟整批整理并同步（会真实改动 sample-library）
python3 scripts/demo_changes.py --revert   # 还原
```

`data/libraries.yml` 里三个演示书库的 `path` 已写成相对路径（`sample-library/main` 等），生成后直接可用。

---

## 四、配置

### 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `DATA_DIR` | `<工程>/data` | 索引库、书库配置所在目录 |
| `CONFIG_PATH` | `$DATA_DIR/libraries.yml` | 书库配置文件 |
| `FRONTEND_DIR` | `<工程>/frontend` | 前端静态目录 |
| `AUTO_APPLY_THRESHOLD` | `0.95` | 置信度达到该值才自动应用 |
| `MATCH_THRESHOLD` | `0.90` | 目录相似度匹配阈值 |
| `ENABLE_ONLINE_FETCH` | `1` | 是否允许在线抓取元数据（内网无外网时设 `0`） |

### libraries.yml

```yaml
auto_apply_threshold: 0.95
match_threshold: 0.90

libraries:
  - key: main                 # 唯一标识
    name: 中图法主库           # 显示名
    path: /books/main         # 容器内路径（compose 里只读挂载）；也支持相对工程根的相对路径，如 sample-library/main
    color: "#409EFF"
    sync_interval: 15         # 预留字段：定时轮询间隔（分钟），当前仅手动同步
    rules:
      max_depth: 6            # 超过该层级的目录折叠到上层
      flatten_below: 0        # 可选：从该层级起不再细分
      treat_root_as_category: true   # 是否把库根下的顶层目录当分类
      detect_clc_code: true   # 从目录名识别中图法类号（如 I24、TP31、K811.1）
      ignore_dirs: ["@eaDir", "temp"]  # 忽略的目录名（隐藏目录自动忽略）
      loose_files_policy: uncategorized  # 散落文件：uncategorized 归入虚拟「未分类」；root 挂在库根
```

---

## 五、变更识别规则（同步引擎）

同步时先拍快照，再与索引库对账，按下列顺序匹配：

**目录**
1. **指纹精确一致**（子树内全部文件的相对路径 + 大小 + 快速指纹）→ 置信度 1.00，自动应用（改名 / 移动）
2. **子树内容相似度**（文件指纹集合的 Jaccard ≥ `match_threshold`，且唯一最优）→ 置信度 = 相似度，≥0.95 才自动应用
3. **同名且内容部分重合**（Jaccard ≥ 0.4）→ 置信度 ≤ 0.89，**只给候选，待确认**
4. **多个候选** → 标记为「存在多个候选」，待确认

**文件**
1. **快速指纹一致**（大小 + 前 1MB 的 sha1）→ 1.00，自动应用
2. **文件名相同但内容已变** → 0.50，待确认
3. **多个候选** → 待确认

**硬性规则**
- **跨库移动永远待确认**（包括跨库目录迁移与跨库文件移动）
- **删除只标记 missing**，不物理删除任何数据；「整理建议 → 已丢失」里可查
- 目录级变更会连带处理子树内的文件，不再单独产生事件（避免同一批变更被重复应用）
- 已存在的待确认变更不会重复生成；被忽略的变更记录在忽略清单里，后续同步不再提示
- 磁盘上已不成立的待确认变更会被标记为「已失效」，避免确认一条已经不成立的变更

**撤销（回滚）**：自动应用或已确认的变更都可以撤销，索引恢复到变更前状态。
注意磁盘上的文件不会被改动——如果磁盘仍是新状态，下次同步会再次识别出这条变更。

---

## 六、当前限制（如实说明）

| 项 | 状态 |
|---|---|
| 定时轮询同步 | **未实现**，目前只有「立即同步」按钮（全库扫描）。`sync_interval` 为预留字段 |
| 虚拟分类（跨库统一分类树） | **未实现**，标记二期 |
| 全文检索 | 使用 SQL `LIKE` 模糊匹配；FTS5 虚表已建但查询未启用 |
| 在线抓取元数据 | 已实现（Google Books → Open Library，带缓存），**演示环境无外网，无法演示**；演示数据使用本地种子元数据 |
| 演示数据的书目信息 | `data/seed_metadata.json` 为**演示用种子数据，非权威书目信息** |
| 演示书库第三级目录 | 为示例细分，类号以《中图法》原表为准；系统不校验类号正确性 |
| Docker 部署文件 | 已提供，但**当前环境没有 Docker，未实跑验证**；演示实例为直接运行 |
| 权限与多用户 | 无登录、无权限控制，局域网内使用 |
| 大文件 | 指纹只取前 1MB + 文件大小，速度优先；极端情况下可能误判重复 |
| 前端资源缓存 | `index.html` 里 CSS/JS 带版本号（`?v=1.5`），升级后浏览器不会用旧缓存；**改完前端记得同步改版本号** |

---

## 七、接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/libraries` | 书库列表（含待确认数、册数） |
| GET | `/api/tree?library_id=` | 目录树 |
| GET | `/api/books` | 图书列表（多维筛选 + 分页 + 排序） |
| GET | `/api/facets?library_id=` | 各维度分面计数 |
| GET | `/api/books/{id}` | 图书详情（文件、标签、相关变更） |
| PATCH | `/api/books/{id}` | 编辑图书信息 / 标签 |
| POST | `/api/books/{id}/fetch-meta` | 在线抓取元数据 |
| GET | `/api/files/{id}/download` | 下载文件 |
| GET | `/api/cover/{id}.svg` | 生成封面 |
| GET | `/api/stats?library_id=` | 数据看板 |
| GET | `/api/changes` | 变更事件与批次（返回 `events` / `batches` / `total` / `limit`） |
| POST | `/api/changes/{id}/decide` | 确认 / 忽略 / 撤销 |
| POST | `/api/changes/batch-decide` | 批量处置 |
| POST | `/api/sync` | 触发同步（始终全库扫描） |
| GET | `/api/issues?library_id=` | 整理建议 |
| GET | `/api/config` | 当前阈值与支持格式 |

---

## 八、更多文档

- [部署手册](部署手册.md)
- [使用手册](使用手册.md)
