# 中图法电子书看板

把 NAS / 本地电脑上按《中国图书馆分类法》整理的电子书文件夹，做成一个**数据看板 + 图书管理系统**：
目录树随本地文件夹自动跟随、多书库独立管理、七种维度浏览、变更可确认可回滚，
并且能自动抽取封面与元数据、批量改元数据、调用 calibre 转换格式。

- 后端：Python 3.12 + FastAPI + SQLite（无其他外部服务依赖）
- 前端：原生 HTML/CSS/JS（无框架、无 CDN 依赖，离线可用），吉卜力手绘风浅色界面
- 部署：Docker（NAS 直接跑）或 `uvicorn` 直接启动
- 可选依赖：calibre（`ebook-convert` / `ebook-meta`）——装了就支持格式转换与元数据写回文件
- 安全：**默认只读扫描**，不修改、不移动、不删除你的电子书；删除只标记「已丢失」，数据保留。
  只有你主动勾选「写回电子书文件」时才会用 calibre 改文件元数据

**当前版本 v2.6.0**，本版新增设置页、封面与元数据自动提取、批量改元数据、数据看板、内置格式转换，并按 `design.md` 重构为吉卜力手绘风；更新内容见 [CHANGELOG.md](CHANGELOG.md)。

完整说明（能力清单、配置、变更识别规则、当前限制、接口一览）见 [docs/README.md](docs/README.md)。

---

## 一、30 秒跑起来（自带演示书库生成脚本）

```bash
git clone https://github.com/lxx2233ljj/clc-ebook-board.git
cd clc-ebook-board
pip install -r backend/requirements.txt
python3 scripts/gen_sample_library.py   # 生成演示书库 sample-library/（3 个库、80 本带封面与元数据的演示书）
scripts/start.sh                        # 默认 http://127.0.0.1:8090 ，PORT=9000 可换端口
```

`data/libraries.yml` 已用**相对路径**指向 `sample-library/`，启动后在页面点「立即同步」即可看到完整的目录树、数据看板与变更中心。

> 演示书库里的电子书由脚本生成（结构合法的 EPUB / PDF，含真实封面与内嵌元数据），体积小，不随仓库分发。

关于 calibre（可选，不装也能用其余功能）：

```bash
sudo apt install calibre          # 或到 calibre 官网装官方版
ebook-convert --version           # 装上后设置页会显示「已就绪」
```

Docker 镜像在构建时已 `apt-get install calibre`，用镜像部署无需在宿主机再装。

```bash
python3 scripts/demo_changes.py            # 模拟一次整批目录整理，看目录随动与变更中心
python3 scripts/demo_changes.py --revert   # 还原
```

### 接自己的 NAS

改 `data/libraries.yml` 里每个书库的 `path`：

```yaml
libraries:
  - key: main
    name: 中图法主库
    path: /books/main        # 绝对路径；Docker 部署时是容器内路径，由 compose 只读挂载
    rules:
      detect_clc_code: true  # 从目录名识别中图法类号（I24、TP31、K811.1 …）
      ignore_dirs: ["@eaDir", "temp"]
```

`path` 也支持相对工程根目录的相对路径（仓库自带的演示配置就是这么写的）。
部署后也可以在页面「设置」里用目录浏览器直接改书库位置，不必手改 YAML。
Docker 部署步骤见 [docs/部署手册.md](docs/部署手册.md)。

---

## 二、目录结构

```
clc-ebook-board/
├── backend/app/           后端：config / db / fingerprint / scanner / meta / extract / convert / sync
│                          main（启动、FTS、查询、同步）+ routes2（设置、书库、总览、批量、提取、转换）
├── frontend/              前端：index.html / styles.css
│                          app.js（状态与列表）+ app2.js（看板与批量任务）+ app3.js（设置与同步）
├── data/
│   ├── libraries.yml      书库清单与库级规则（部署时改这个，也可在设置页里改）
│   ├── settings.json      设置页偏好（自动生成）
│   ├── covers/            抽取出来的封面图（自动生成）
│   ├── converted/         格式转换产物（自动生成）
│   └── seed_metadata.json 演示用种子元数据（真实部署可删）
├── docker/                Dockerfile + docker-compose.yml
├── scripts/
│   ├── start.sh                     直接启动
│   ├── gen_sample_library.py        重新生成演示书库
│   ├── demo_changes.py              模拟整批整理（演示随动）
│   └── build_snapshot.py            把运行中的系统打包成单文件只读快照
├── docs/                  README / 部署手册 / 使用手册
├── CHANGELOG.md           版本更新记录
└── sample-library/        演示书库（由 gen_sample_library.py 生成，不入库）
```

`data/library.db`（索引库）、`data/seed_metadata.json`（演示种子元数据）与 `dist/`（静态快照产物）**不入库**，均可由脚本重建。

---

## 三、文档

| 文档 | 内容 |
|---|---|
| [CHANGELOG.md](CHANGELOG.md) | 各版本更新记录 |
| [docs/README.md](docs/README.md) | 能力清单、配置、变更识别规则、当前限制、接口一览 |
| [docs/部署手册.md](docs/部署手册.md) | Docker / 直接运行部署、环境变量、备份与排错 |
| [docs/使用手册.md](docs/使用手册.md) | 界面各区域操作说明、设置页、封面与元数据、批量编辑、格式转换 |

---

## 四、说明

- 演示书库里的电子书都是**生成的示意文件**（EPUB / PDF / TXT 结构合法、封面与元数据为示意内容），仅用于演示系统能力。
- `data/seed_metadata.json` 是**演示用种子书目数据，非权威书目信息**。
- 定时轮询同步、虚拟分类（跨库统一分类树）尚未实现；格式转换依赖服务器上的 calibre，详见 docs/README.md「当前限制」。
- 本仓库暂未附带 LICENSE，授权方式由仓库所有者决定。
