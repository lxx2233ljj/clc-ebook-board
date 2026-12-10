# 中图法电子书看板

把 NAS / 本地电脑上按《中国图书馆分类法》整理的电子书文件夹，做成一个**看板 + 管理系统**：
目录树随本地文件夹自动跟随、多书库独立管理、七种维度浏览、变更可确认可回滚。

- 后端：Python 3.12 + FastAPI + SQLite（无其他外部服务依赖）
- 前端：原生 HTML/CSS/JS（无框架、无 CDN 依赖，离线可用）
- 部署：Docker（NAS 直接跑）或 `uvicorn` 直接启动
- 安全：**只读扫描**，绝不修改、移动、删除你的任何电子书文件；删除只标记「已丢失」，数据保留

完整说明（能力清单、配置、变更识别规则、当前限制、接口一览）见 [docs/README.md](docs/README.md)。

---

## 一、30 秒跑起来（自带演示书库生成脚本）

```bash
git clone https://github.com/lxx2233ljj/clc-ebook-board.git
cd clc-ebook-board
pip install -r backend/requirements.txt
python3 scripts/gen_sample_library.py   # 生成演示书库 sample-library/（3 个库、83 个占位文件）+ 种子元数据
scripts/start.sh                        # 默认 http://127.0.0.1:8090 ，PORT=9000 可换端口
```

`data/libraries.yml` 已用**相对路径**指向 `sample-library/`，启动后在页面点「立即同步」即可看到完整的目录树、数据看板与变更中心。

> 演示书库里的电子书是**占位文件**（含二进制 EPUB），所以不入库，由 `gen_sample_library.py` 一条命令生成。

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
Docker 部署步骤见 [docs/部署手册.md](docs/部署手册.md)。

---

## 二、目录结构

```
clc-ebook-board/
├── backend/app/           后端：config / db / fingerprint / scanner / meta / sync / main
├── frontend/              前端：index.html / styles.css / app.js
├── data/
│   ├── libraries.yml      书库清单与库级规则（部署时改这个）
│   └── seed_metadata.json 演示用种子元数据（真实部署可删）
├── docker/                Dockerfile + docker-compose.yml
├── scripts/
│   ├── start.sh                     直接启动
│   ├── gen_sample_library.py        重新生成演示书库
│   ├── demo_changes.py              模拟整批整理（演示随动）
│   └── build_snapshot.py            把运行中的系统打包成单文件只读快照
├── docs/                  README / 部署手册 / 使用手册
└── sample-library/        演示书库（由 gen_sample_library.py 生成，不入库）
```

`data/library.db`（索引库）、`data/seed_metadata.json`（演示种子元数据）与 `dist/`（静态快照产物）**不入库**，均可由脚本重建。

---

## 三、文档

| 文档 | 内容 |
|---|---|
| [docs/README.md](docs/README.md) | 能力清单、配置、变更识别规则、当前限制、接口一览 |
| [docs/部署手册.md](docs/部署手册.md) | Docker / 直接运行部署、环境变量、备份与排错 |
| [docs/使用手册.md](docs/使用手册.md) | 界面各区域操作说明、变更中心、目录随动 |

---

## 四、说明

- 演示书库里的电子书都是**占位文件**（EPUB / PDF / TXT 结构合法、内容为示意），仅用于演示系统能力。
- `data/seed_metadata.json` 是**演示用种子书目数据，非权威书目信息**。
- 定时轮询同步、虚拟分类（跨库统一分类树）尚未实现，详见 docs/README.md「当前限制」。
- 本仓库暂未附带 LICENSE，授权方式由仓库所有者决定。
