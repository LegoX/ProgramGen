# ProgramGen 用户指南

<!-- generated:slogan -->
**让 agent 完成长程编程任务：规模化的环境构建**
<!-- endgenerated:slogan -->

[English](en.md) · [项目概览](../README.zh-CN.md) · [网页文档](https://programgen-public-docs.pages.dev/zh/guide/)

<!-- section:contents -->
## 目录

- [理解 ProgramGen](#理解-programgen)
- [生成第一个任务](#生成第一个任务)
- [任务示例](#任务示例)
- [输入仓库](#输入仓库)
- [配置与预算](#配置与预算)
- [输出与恢复](#输出与恢复)
- [使用与扩展更多任务模式](#使用与扩展更多任务模式)
- [排障](#排障)

<!-- section:understand-programgen -->
## 理解 ProgramGen

ProgramGen 从真实仓库构建**高质量的长程代码任务**：agent 从零重现程序行为，
或根据规格重建仓库，完成规划、编码、构建和调试。
通过认证的任务配套运行环境和隐藏评分器，可用于 agentic 训练与评测。
两种模式均输出 Harbor 格式，Reverse 还支持 ProgramBench 原生格式。

<!-- section:what-the-pipeline-contributes -->
### 管线提供的核心能力

<!-- generated:advantages -->
- **两种模式，一条管线。** Forward 和 Reverse 共用一条生成管线，添加新任务模式时也能复用。
- **长程任务经过验证。** 任务发布前必须通过严格的验收检查，你可以按需提高验收门槛。
- **批量生成成本更低。** 先筛掉无法构建的仓库，中断后从未完成的步骤继续，省去重复开销。
- **学到的能力可以迁移。** 从零构建软件的训练，也能提升修复缺陷、实现新功能和完成终端任务的表现。
<!-- endgenerated:advantages -->

<!-- generated:extension-intro -->
**复用管线，扩展自己的任务。** 新模式可以沿用环境构建、模型调用、修复、认证和并发生成流程。扩展方向与实现步骤见[使用与扩展更多任务模式](#使用与扩展更多任务模式)。
<!-- endgenerated:extension-intro -->

<!-- section:from-repository-to-publication -->
### 从仓库到任务成品

两种模式都先检查仓库和构建环境，再生成任务，按检查结果尝试修复，最后完成认证。

```text
reverse
  构建参考程序 → 观察程序行为 → 生成并验证行为测试
  → 整理使用文档 → 组装任务 → 认证并保存结果

forward
  构建环境 → 运行原库测试 → 编写功能与 API 规格
  → 移除原实现 → 离线验证参考解 → 认证并保存结果
```

Reverse 根据参考执行和错误对照的结果改进测试；Forward 按功能审查规格并补齐遗漏的 API 要求。
修复次数有上限，失败原因和工作状态会保留，质量标准始终一致。

<!-- section:choose-a-mode -->
### 选择模式

| | `reverse` | `forward` |
| --- | --- | --- |
| 解题目标 | 重现程序的外部可观察行为 | 重建仓库规格说明所描述的实现 |
| agent 获得的上下文 | 清理后的使用文档、起始文件、黑盒参考接口 | 完整规格说明、去除原实现的项目骨架 |
| 参考依据 | 固定 commit 构建的可执行文件 | 原始实现，验证时通过参考补丁恢复 |
| 隐藏测试 | 生成后在真实程序上验证的行为测试 | 实际运行的仓库测试及 API 要求、导入路径和函数签名 |
| 输出格式 | Harbor、ProgramBench 原生格式，或两者 | Harbor |
| 合适的输入 | 具有可用 CLI／执行入口和使用文档的程序 | 测试可运行、功能可以描述清楚的库或程序 |

<!-- section:reverse-learn-behavior-implement-the-program -->
#### Reverse：观察行为，实现程序

例如，agent 查询参考 CLI、阅读使用文档，然后实现替代程序。
Harbor 布局中的真实参考程序运行在独立 oracle 容器里。
`/reference/executable` 是客户端，不是真实二进制；隐藏评分器检查提交的实现。

<!-- generated:reverse-contract -->
**Reverse 要求独立实现程序。** Agent 根据配套文档和黑盒参考学习程序行为，可使用离线环境支持的语言。提交的源码须通过 `compile.sh` 构建 `/workspace/executable`，不能获取、复制或调用目标工具的已有实现来完成任务。
<!-- endgenerated:reverse-contract -->

<!-- section:forward-read-the-specification-rebuild-the-repository -->
#### Forward：阅读规格，重建仓库

例如，agent 按生成的规格说明重建一个 Python 库的公共 API。
起始项目保留必需的骨架和环境，移除了目标实现。原仓库测试保持隐藏；
原始实现仅供参考和验证角色使用。解题过程中不提供参考查询。

内置模式名称只有 `reverse`、`forward`。ProgramBench 和 NL2Repo 分别用于考察逆向工程与
正向工程能力，是 benchmark 名称，不是模式别名。方向描述的是解题任务；任务构建仍从真实仓库开始。

<!-- generated:lego-rl-intro -->
[<img src="assets/legorl_emblem.png" alt="Lego-RL" width="48">](https://github.com/LegoX/Lego-RL) **[Lego-RL](https://github.com/LegoX/Lego-RL)** · 我们团队的 agentic RL 框架，可在 agent 原生 harness 中，使用 ProgramGen 的 Harbor 任务、配套环境和评分器奖励进行在线训练。
<!-- endgenerated:lego-rl-intro -->

<!-- section:your-first-task -->
## 生成第一个任务

当前预览需要 GitHub 仓库访问权限，以及已提供的网站登录信息。
按下文从源码安装，再选择模式预设。

推荐从下面固定的 **Forward/Python** 例子开始，依次准备资源、配置模型、执行命令并确认认证结果。

<!-- section:1-prepare-the-machine -->
### 1. 准备机器

准备 **Linux/x86_64、Python 3.11+、Git、Docker（含 Compose）和 bubblewrap**，
启用非特权用户命名空间。在 Ubuntu/Debian 上可运行
`sudo apt-get install bubblewrap`；当前用户需能访问 Docker。
生成模型服务必须支持 **Anthropic Messages 和工具调用**。
构建时需能访问 GitHub、依赖源及容器镜像源。
Reverse 还要求 Docker 主机支持 Landlock ABI 3+（启用 Landlock 的 Linux 6.2+）。
详见[支持的输入](#支持的语言与构建要求)。

先确认本机工具可用：

```bash
python3 --version
git --version
docker info
```

CPU、内存和磁盘需求取决于输入仓库。建议先生成一个任务；资源较少时降低并发数。
同时运行两个各占 4 CPU／8 GiB 的任务时，还需为镜像构建、验证和主机本身留出资源。
编译大型原生项目可能需要提高资源上限。有些参考程序的外部行为会调用 Go 等工具，
这时还需准备相应的宿主运行时。

<!-- section:2-install-and-create-a-work-directory -->
### 2. 安装并准备工作目录

```bash
git clone https://github.com/LegoX/ProgramGen.git
cd ProgramGen
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c tools/tested-constraints.txt -e '.[sdk]'
mkdir -p ../programgen-work
cp configs/forward.toml ../programgen-work/programgen.toml
cd ../programgen-work
```

安装时的 `[sdk]` 选项会一并安装 Claude Code SDK 执行器。
配置服务地址且模型名不是 Claude 系列时，使用内置 Messages 执行器。
上述安装步骤会准备好这两种执行方式。

生成工作应放在源码仓库之外，避免会自行寻找 Git 仓库的参考程序读到 ProgramGen 的元数据。
后续路径均假定 `ProgramGen/` 与 `programgen-work/` 为相邻目录。

<!-- section:3-configure-the-model -->
### 3. 配置模型

编辑 `programgen.toml` 中的字段：

<!-- generated:model-setup -->
```toml
[agent]
api_base_url = "https://your-api.example/v1"
model = "your-model"
# auth_scheme = "bearer"
```

远程服务请使用 HTTPS。HTTP 仅支持本机回环地址。
<!-- endgenerated:model-setup -->

保留预设中的其他配置节。服务地址允许包含末尾的 `/v1`；
模型名称需与服务提供的名称完全一致。凭证放在环境变量中：

```bash
export ANTHROPIC_API_KEY=your-model-service-key
# search 需要；克隆公开的输入仓库通常不需要。
export GITHUB_TOKEN=your-github-token
```

默认认证方式是 `x-api-key`。网关要求 Bearer 认证时，取消 `auth_scheme = "bearer"` 的注释。
除了 API key 有效，还需确认服务支持 Messages 协议和工具调用。

<!-- section:4-generate-a-forward-task -->
### 生成 forward 任务

以下固定 Python 输入曾生成过通过完整认证的任务；每次重新生成的任务仍需单独构建和验证。

```bash
programgen create --repo pallets/itsdangerous --check
programgen create --repo pallets/itsdangerous \
  --ref 672971d66a2ef9f85151e53283113f33d642dabd
```

`--check` 检查实际使用的配置，不访问 GitHub 或模型服务，也不检查 Docker 可用性、
不认证任务。实际生成会先检查资源，再构建环境、运行测试并编写规格说明，
并在隔离环境中运行任务自带的评分器。

成功后，标准输出包含 `task_dir`、`mode` 和 `"certified": true`。
以命令打印的任务路径为准，结果保存在配置指定的 `tasks/` 目录下。
进度输出到标准错误。失败会打印具体原因并以非零状态退出；
已有成功样例不代表每次新运行都能通过。

<!-- section:inspect-your-first-task -->
### 查看成功产物

保持在 **`programgen-work/`** 中。成功命令会打印包含以下字段的 JSON
（下面的路径仅为示意）：

<!-- generated:success-output -->
```json
{"certified": true, "mode": "forward", "status": "promoted", "task_dir": "tasks/.../harbor/pallets__itsdangerous.672971d"}
```
<!-- endgenerated:success-output -->

把实际 `task_dir` 填入变量，再查看任务说明和设置：

```bash
TASK_DIR="/absolute/path/from/task_dir"
export TASK_DIR
head -n 35 "$TASK_DIR/instruction.md"
cat "$TASK_DIR/task.toml"
```

`instruction.md` 是解题 agent 阅读的任务说明，`task.toml` 描述资源与环境。
隐藏测试和参考解由 runner 保持私有；解题 agent 只获得公开的任务说明与工作目录。
[用 Harbor 运行这个任务](#通过-harbor-收集轨迹)。

`create` 和 `produce` 都会在输出根目录的 `promoted.jsonl` 中记录已认证结果。
Promote 写入通过认证的本地产物，不会自动上传任务。
以实际打印的路径为准；请同时查看输出中的认证状态。


<!-- section:5-try-reverse -->
### 生成 reverse 任务

以下固定 Rust 输入曾生成过通过完整认证的任务；每次重新生成的任务仍需单独构建和验证。
在 `programgen-work/` 中复制 Reverse 预设，并构建一次工具链镜像：

```bash
cp ../ProgramGen/configs/reverse.toml reverse.toml
(cd ../ProgramGen && docker build -t programgen-toolchain:local -f tools/images/Dockerfile .)
```

按前面的模型配置步骤，填写 `reverse.toml` 的模型地址、名称和认证方式，再运行：

```bash
programgen create --config reverse.toml --repo 1password/typeshare \
  --ref 7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5 --binary typeshare --check
programgen create --config reverse.toml --repo 1password/typeshare \
  --ref 7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5 --binary typeshare
```

`binary` 指定要构建的可执行程序；该预设输出 Harbor 任务。`--check` 只检查配置，
不检查 Docker 或模型服务。实际生成会构建参考程序、生成并验证行为测试、
整理使用文档，并在隔离环境中运行任务自带的评分器。Docker 主机需支持 Landlock ABI 3+。

成功后，标准输出包含 `task_dir`、`mode` 和 `"certified": true`；以打印的路径为准。
进度输出到标准错误。失败会打印具体原因并以非零状态退出；
已有成功样例不代表每次新运行都能通过。

<a id="任务成品预览"></a>

<!-- section:task-previews -->
## 任务示例

<!-- generated:task-previews -->
通过两个任务示例，了解 agent 要完成什么、核心输出文件以及已记录的验证结果。

<!-- section:reverse-task-example -->
### Reverse 模式: 1password/typeshare

让 agent 阅读文档、查询隔离参考服务，从零重建 typeshare CLI。提交由 compile.sh 构建的实现，由隐藏测试检查行为。

**行为示例:** 把带类型标注的 Rust 数据结构转换为其他语言的类型声明，并保持文档描述的 CLI 行为。Harbor 中 /reference/executable 是服务客户端，真实参考二进制位于 agent 容器之外。

源仓库: [1password/typeshare](https://github.com/1password/typeshare/tree/7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5)

[任务说明模板](previews/reverse/instruction.md) · [查看示例 task.toml](previews/reverse/task.toml)

**核心输出文件**

````text
1password__typeshare.7d3189c/
  instruction.md
  task.toml
  environment/
  tests/test.sh
  solution/
````

**任务验证记录**

| 检查项 | 结果 |
| --- | --- |
| 测试数 | 262 |
| 参与计分的行为类别 | 10 |
| 参考服务行为一致性 | 1.0 |
| 参考实现得分 | 1.0 |
| 参考实现再次运行的得分 | 1.0 |
| 空实现 | 0.0 |
| 原样复制参考程序的提交 | 0.0 |

这些得分用于验证该任务，不是模型评测成绩。空实现的本次得分不改变质量章节中说明的通过条件。

以下记录对应的任务文件： [验证时使用的任务说明](previews/reverse/certified-instruction.md).

<!-- section:forward-task-example -->
### Forward 模式: pallets/itsdangerous

让 agent 根据规格和公开骨架，从零重建 ItsDangerous 签名库，保持 Python 公开 API 兼容，并通过隐藏仓库测试。

**行为示例:** 签名数据经验证后应恢复原值，篡改后的值应被拒绝；实现签名、序列化、过期校验等行为，保持 Python API 兼容。

源仓库: [pallets/itsdangerous](https://github.com/pallets/itsdangerous/tree/672971d66a2ef9f85151e53283113f33d642dabd)

[阅读 instruction.md](previews/forward/instruction.md) · [查看示例 task.toml](previews/forward/task.toml)

**核心输出文件**

````text
pallets__itsdangerous.672971d/
  instruction.md
  task.toml
  environment/
  tests/test.sh
  solution/
````

**任务验证记录**

| 检查项 | 结果 |
| --- | --- |
| 测试数 | 297 |
| 规格说明词数 | 11569 |
| 参考实现得分 | 1.0 |
| 参考实现再次运行的得分 | 1.0 |
| 空实现 | 0.0 |

这些得分用于验证该任务，不是模型评测成绩。空实现的本次得分不改变质量章节中说明的通过条件。

instruction.md 说明任务目标；task.toml 描述资源与环境；environment/ 保存环境搭建文件；tests/test.sh 执行隐藏评分；solution/ 保存私有参考解。
<!-- endgenerated:task-previews -->

<!-- section:repository-inputs -->
## 输入仓库

<!-- section:supported-languages-and-build-contracts -->
### 支持的语言与构建要求

| 语言／生态 | Reverse 默认支持 | Forward 支持 |
| --- | --- | --- |
| Python | 解释型入口暂不允许 promote | Python 安装要求与 pytest 测试 |
| Go | 可执行包目标 | Go 测试及声明的工具链、模块依赖 |
| Rust | Cargo 可执行目标 | Cargo 测试及声明的工具链、依赖 |
| JavaScript / TypeScript | 解释型入口暂不允许 promote | Node 运行时、支持的测试命令和必需构建 |
| Java | 默认 reverse 构建检查不接受 Maven/Gradle | Maven/Gradle wrapper、JDK 选择、JUnit 报告 |
| C / C++ | 支持的 CMake／Make／Autotools 原生可执行构建 | 原生构建／测试适配，包括 C/C++ 混合项目 |

Reverse 在接受任务前检查实际构建的程序：需要 Linux/x86_64 ELF 可执行文件，不能附带私有运行时包、
自定义加载器／库搜索路径或嵌入式解释器；动态依赖目前限于系统 C/C++ 运行时。
其他库和运行时适配尚未认证。即使文件格式为 ELF，也必须通过隔离检查。
Agent 仍可以选择环境中可用的语言编写答案。开放任意进程内插件或读取自身实现信息的程序
需要专门适配，本项目尚不承诺通用支持这类接口。

Harbor 参考服务使用独立用户、仅允许执行的文件权限和 Landlock 隔离机制来运行参考程序。
最多同时处理四个请求，stdin 上限 8 MiB，每个输出流上限 16 MiB，单次执行限时 60 秒；
超过限制时会返回明确错误。ProgramBench 原生镜像限制参考程序为仅可执行，并使用不能通过包管理器提权的普通用户；
运行时须关闭互联网，不要覆盖镜像用户或挂载私有任务文件。

认证记录会注明当时使用的实现版本和验证策略，任务预览也会标明版本与认证日期。
如果某个任务采用的是旧版隔离策略，使用前应按当前要求重新验证，或生成新任务。

支持情况分三个层次：语言适配器规定如何构建和测试；真实容器用例验证这些步骤；
任务通过 promote 则还需要满足规格与质量要求。已有记录如下：

| 语言 | 真实容器用例 | 已记录的真实仓库验收 |
| --- | --- | --- |
| Python | Forward 环境修复 | Forward `itsdangerous`（公开预览） |
| Go | Forward 环境修复 | Forward `BurntSushi/toml` |
| Rust | Forward 环境修复 | Reverse `typeshare`（公开预览） |
| JavaScript / TypeScript | 两种语言的 Forward 用例 | 此处尚无通过 promote 的仓库样例 |
| Java | Forward 环境修复 | 此处尚无通过 promote 的仓库样例 |
| C / C++ | 两种语言的 Forward 用例 | 此处尚无通过 promote 的仓库样例 |

这些是特定用例的历史记录，不代表各语言的批量成功率。

支持某种语言不代表所有同语言仓库都能通过。仓库声明的运行版本、依赖、入口发现和测试报告
仍需兼容。不保证任意语言、任意 monorepo 或依赖外部服务的测试均可使用。
Python 的仓库分析最深入，并有实测覆盖率门槛；其他语言不具有同样的 Python 覆盖率保证。

任务运行环境按仓库声明选择。默认版本表提供 Python 3.10–3.13、Node 18/20/22、
Java 8/11/17/21；Rust 和 Go 使用仓库声明且受支持的工具链版本。
这些版本用于任务内部；运行 ProgramGen 本身仍需 Python 3.11+。
仓库锁定的版本冲突或不受支持时会报错。`[runtime_matrix]` 可调整可用运行版本；
增加新语言还需要相应的语言适配器。

<!-- section:candidate-files -->
### 候选文件

`examples/candidate.jsonl` 包含两个模式各十条独立输入，是待处理的仓库列表，
不是已经生成的任务。使用方式：

```bash
cp ../ProgramGen/examples/candidate.jsonl candidates.jsonl
```

JSONL 每行一个对象。批次输入使用完整、不可变的 40 位 commit：

```json
{"repo":"pallets/itsdangerous","commit":"672971d66a2ef9f85151e53283113f33d642dabd","mode":"forward"}
{"repo":"1password/typeshare","commit":"7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5","mode":"reverse","binary":"typeshare"}
```

批次输入必须包含 `repo`、`commit`。省略 `mode` 时使用生产配置的默认模式。
`binary` 可选，但对 reverse 通常有帮助；Go 根包常用 `"binary":"."`。

`examples/candidates.full.jsonl` 是更大的导出输入列表，格式与小样例一致。
首次实践推荐使用小列表。列表中的仓库仍需经过构建和质量检查，不保证每条都能生成成功任务。

还支持 JSON 数组、gzip JSONL、`repo_key`／`commit_sha` 输入字段，以及只读 Hugging Face 输入清单（manifest）。
加载 manifest 时检查记录的行数和哈希。读取这类清单后仍在本机生成任务，不涉及分布式分片调度。
导出工具见 [tools/collect_candidates.py](../tools/collect_candidates.py)。

<!-- section:batch-generation -->
### 批量生成

<!-- section:process-the-example-list -->
#### 处理示例列表

在已配置的 `programgen-work` 目录中运行：

```bash
cp ../ProgramGen/examples/candidate.jsonl candidates.jsonl
programgen produce --check
programgen produce
```

forward 预设选择它对应的十条输入。处理另一模式：

```bash
programgen produce --config reverse.toml --check
programgen produce --config reverse.toml
```

`produce --check` 检查输入记录和实际使用的配置，不请求模型、不克隆、不构建。
实际生产会进行环境预检查。某个候选未通过构建或质量检查时，其他候选仍会继续处理。

<!-- section:search-for-new-inputs -->
#### 搜索新输入

```bash
programgen search --check
programgen search
```

search 按 `[search].query` 和 `limit` 搜索仓库，确定每个仓库的 commit，再写入配置指定的候选文件，
会**覆盖该文件**。要保留样例输入，修改 `[search].output`，
再把 `[produce].candidates` 指向这个新路径。
搜索仅发现候选，不证明它们可以构建或满足任务质量要求。

<!-- section:run-both-modes-in-one-batch -->
#### 同一批次运行两个模式

在 `programgen.toml` 中将原有 `modes` 替换为：

```toml
[produce]
modes = ["reverse", "forward"]
```

保留 `[produce]` 其他字段，并先构建 reverse 工具链。
各模式使用自己的默认质量设置；共享配置中明确填写的参数会覆盖对应默认值。
需要各模式使用不同设置时，在已有的 `[produce]` 节中添加以下字段：

```toml
create_configs = {reverse = "reverse.toml", forward = "forward.toml"}
```

先在工作目录中创建这两个文件，并分别填写服务地址和模型：

```bash
cp ../ProgramGen/configs/reverse.toml reverse.toml
cp ../ProgramGen/configs/forward.toml forward.toml
```

两个路径均相对于 `produce` 使用的配置文件；各文件中的 mode 必须与其对应模式一致。
`produce --check` 检查预设路径、共享设置和候选模式。
所有任务都在本机运行，不跨节点分配分片。

<!-- section:command-options-at-a-glance -->
#### 常用命令参数

| 命令 | 常用参数 |
| --- | --- |
| `search` | `--config PATH`、`--check`、`--token-file PATH` |
| `create` | `--config PATH`、`--repo OWNER/NAME`、`--ref SHA`、`--mode`、`--binary`、`--output-format`、`--resume`、`--check` |
| `produce` | `--config PATH`、`--check`、`--check --detailed`；并发和恢复在 TOML 中设置 |
| `verify` | 任务路径、`--level {layout,quality,full}`、`--evidence NEW_DIRECTORY` |

`produce --check` 默认输出精简汇总，增加 `--detailed` 可获取逐候选 JSON 记录。
TOML 布尔值使用不带引号的 `true`/`false`；参数类型和资源上限不合法时会在生成前报错。

完整参数见 `programgen COMMAND --help`。
配置检查的作用见前文，不等同于资源和服务可用性检查。

<!-- section:configuration-and-budgets -->
## 配置与预算

<!-- section:which-file-to-use -->
### 选择配置文件

选择 [forward.toml](../configs/forward.toml) 或 [reverse.toml](../configs/reverse.toml)，
文件注释会解释各项设置。将选中的文件复制为 `programgen.toml`，
或通过 `--config PATH` 指定。`search`、`create`、`produce` 默认读取 `programgen.toml`。

首次运行先填写模型服务地址、模型名称和服务要求的认证方式。
其余参数的用途见文件注释；服务信息使用占位符，凭证通过环境变量提供。

升级已有的 Forward 预设时，将规格设置移入 `[docs]` 表。若文件已有 `[docs]`，
将字段合并到该表。请使用与已安装生成器来自同一源码提交的预设。

<!-- section:credentials-and-paths -->
### 凭证与路径

| 设置 | 含义 |
| --- | --- |
| `[agent].api_base_url` | Messages 兼容服务地址，也可通过 `ANTHROPIC_BASE_URL` 提供 |
| `[agent].model` | 服务提供的准确模型名称；以 Claude 开头的名称使用 SDK 执行器 |
| `ANTHROPIC_API_KEY` | 模型凭证；用 `[agent].auth_token_env` 可选择其他环境变量 |
| `[agent].auth_scheme` | 默认 `x-api-key`；网关要求 Bearer 认证时设置为 `bearer` |
| `GITHUB_TOKEN` / `GH_TOKEN` | GitHub 搜索凭证；显式 `search --token-file PATH` 或 `[search].token_file` 优先 |
| `[create].mode` | 单任务模式；命令行 `--mode` 优先 |
| `[produce].modes` | 从输入列表选择的模式；两份示例各选择一种 |
| `[produce].candidates` | 批次输入路径，相对配置文件 |
| `[produce].output` | 批次输出根目录，相对配置文件 |

GitHub 搜索优先从环境变量读取令牌。若使用令牌文件，请保存到仓库外，例如 `~/.config/programgen/github-token.txt`。

search 和 produce 的路径相对配置文件。单任务 create 的路径相对当前工作目录。
以 CLI 打印的任务路径为准。显式配置 token 文件时，该文件必须存在。

<!-- section:concurrency-and-execution-limits -->
### 并发与执行上限

下表列出**公开示例配置实际使用的默认值**，包括配置文件省略但由程序补入的参数。
直接调用内部 Python 类时，其默认值可能不同。

<!-- generated:budgets -->
| 设置 | 示例／默认值 | 用途 |
| --- | --- | --- |
| `[produce].workers` | 2 | 当前机器上的任务并发数 |
| `[runtime].cpu_limit` / `memory_limit` | `"4"` / `"8Gi"` | 采用这些资源设置的容器所用 CPU／内存上限 |
| `[agent].timeout_seconds` / `max_turns` | 5,400 / 80 | 每次会话的时长上限（秒）和 agent 最大轮数 |
| `[runtime].timeout_seconds` | 3,600 | 运行环境构建／执行的时间上限（秒） |
| `[create].max_repair_attempts` | 1 | 任务质量修复的最大尝试次数 |
| `[tests].max_iters` | 4，reverse | 测试生成尝试次数 |
| `[docs].capability_workers` | 4，forward | 每个任务同时编写功能规格的会话数 |
| `[docs].max_capabilities` | 12，forward | 规格分组预算。LLM 大纲可以为未归类的组件增加一个分组。 |
| `[env].repair_attempts` / `repair_timeout_seconds` | 2 / 300 | 环境搭建方案数／共用的模型响应时间（秒） |
| `[env].max_measured_tests` | 500 | 测试数量预算；能否筛选取决于语言适配器，`0` 表示不限 |
| `[docs].max_document_words` | 12,000 | 规格长度预算（按词数）；必需内容可超出预算，`0` 表示不限 |
<!-- endgenerated:budgets -->


每个 Forward 任务可以同时调用多个模型会话，分别编写不同功能的说明，其他阶段也会调用模型。
因此，任务并发数并不等于模型请求总并发数。资源或 API 容量有限时，先设置
`workers = 1`、`capability_workers = 1`。

**没有强制的美元费用上限或整个任务的统一截止时间。** 各会话、阶段和重试次数分别受到限制，
费用和总时长取决于仓库与模型服务，请在模型服务平台查看实际费用。
需要调整时修改对应 TOML 节中的预算，质量门槛保持不变。
超出标准预算的 Forward 任务会保留必需内容，并标记 `pool="hard"`。

对于响应较慢的 **SDK** 网关，可选设置 `export API_TIMEOUT_MS=900000`，
将单次请求上限设为 15 分钟（毫秒单位）。`[agent].timeout_seconds` 是整个会话上限（秒），
仅增加会话上限不会改变 300 秒的 HTTP／网关超时。
`PROGRAMGEN_AGENT_IDLE_TIMEOUT_SECONDS` 控制 SDK 流允许连续无响应的时长（默认至多 600 秒）；
仅在服务确实有更长时间不返回流式消息时，再将其设为 900。网关自身可能仍会更早终止请求。
这些环境变量仅适用于 SDK，不影响直接调用 Messages 的执行器。短 API 预检查不能保证长生成请求成功；
反复超时时应保留失败记录，选择可用且兼容的模型服务后继续运行。

Forward 还会在撰写规格前检查已安装的 Node 依赖是否包含目标包的实现副本。
`target-dependency-copy` 表示候选被拒绝；可更换候选，或在有回归验证的前提下修复依赖隔离。
发布前仍会对最终镜像执行完整的源码与历史隔离检查。

<!-- section:multilingual-environment-repair -->
### 多语言环境修复

Forward 先按语言适配器的步骤搭建环境，再根据报错修复缺失的依赖或前置条件，
必要时可让 agent 在预算内提出新的搭建方案。按规则修复最多六轮；
agent 默认最多提出两个方案，共用 300 秒模型响应时间，并受运行环境时间上限约束。

agent 可以建议允许的依赖、构建命令和有限环境变量，不能修改源码、测试或锁文件，
不能替换测试命令、增加测试过滤条件或降低质量门槛。
ProgramGen 会在 Docker 中重新构建环境并运行测试。缺少外部服务或源码本身有缺陷时，
会保留对应失败，不会通过修改测试掩盖问题。

修复覆盖 Python 安装前置条件、Node 版本和构建要求、Go 模块／cgo、Rust 原生依赖、
Java JDK／Maven／Gradle，以及 C/C++ 头文件或共享库，不代表自动支持任意新语言。

设置 `[env].repair_agent = false` 可关闭 agent 辅助修复及其搭建方案缓存。
只有任务通过完整认证后，环境搭建方案才会缓存七天；再次使用时仍需重新构建和运行测试。

<!-- section:feature-scope-and-difficulty -->
### 功能范围与难度

Forward 目前没有将大仓库按功能选取为独立子任务的配置。
测试预算可对 Python 测试进行抽样，部分语言适配器仍执行完整套件。
`[docs].max_capabilities` 控制规格分组，并保留剩余组件的功能要求。
LLM 大纲可以为未归类的组件额外增加一个分组。
`max_document_words` 会精简文字，但保留必需的实现要求。
超出标准预算的任务可以完整保留并标记为 `hard`。该标签描述任务规模，
不表示已根据解题 agent 的成功率评定难度。

首次实践建议选择较小且测试充分的仓库。减少测试数量或文档长度预算并不能保证实现任务更容易。


<!-- section:outputs-and-recovery -->
## 输出与恢复

<!-- section:find-a-successful-result -->
### 找到成功结果

`create` 和 `produce` 采用下面的输出结构。新结果先在临时目录完成认证，通过后再替换已有结果。
`create` 打印任务目录和认证状态，完整验证记录保存在任务目录内。
批量生成时，进度日志写入标准错误，JSON 汇总写入标准输出：

```text
tasks/
  promoted.jsonl                已接受、通过完整认证的任务
  failed.jsonl                  未通过检查的候选及执行错误
  reverse/IDENTITY/
    .publication.json          任务文件和认证记录
    harbor/programgen/TASK/    reverse 的 Harbor 输出
    native/                    请求时的原生输出
  forward/IDENTITY/
    .publication.json          任务文件和认证记录
    harbor/TASK/               forward 的 Harbor 输出
.programgen/produce/            各候选的状态与日志
```

请求原生输出时，内容位于发布目录的 `native/` 下。
以 `promoted.jsonl` 中的路径为准，其记录描述成功输出。
仅存在目录或进程运行结束不代表认证成功。

批次汇总包含 `promoted`、`skipped`、`failed`、`rejected`、`errors`。
含正常拒绝的批次可以以零状态退出；执行错误使其以非零状态退出。
需要确认确实获得了 promoted 任务。

读取 Forward 生成产物的脚本应使用任务状态中的 `forward/` 目录和存放实例记录的
`forward_instances/` 目录。通过 Python API 重建历史证据时，如果原始 Forward 状态
存放在其他名称的目录中，可传入 `forward_state_dir`。

<!-- section:resume-after-interruption -->
### 中断后恢复

重复运行同一个 `programgen produce` 命令；两份示例均默认开启恢复。
跳过已完成任务前，会核对输入、实际配置、生成器实现、任务文件哈希和认证记录。
相同输入使用同一个任务标识，避免重复生成。

输出缺失或损坏时，从保留状态重建并重新验证。
更改输入、模式、执行目标或实际配置后，会使用另一组工作状态；原有失败记录仍保留，便于排查。
单任务使用 `create --resume`，并保持仓库、commit 和配置一致。

使用同一输出目录的工作进程通过任务锁协调，并共用本机并发上限。
输出目录空闲时可以调整 `workers`，也可以从 `create` 转为 `produce`；
同时使用同一输出目录的运行需要采用相同并发上限。
新结果先保存在临时目录，认证后再一次性替换目标目录；中断时上一份完整结果仍然保留。
恢复时也会根据有效的发布记录补回遗漏的 `promoted.jsonl` 记录，不重新生成任务。
Ctrl+C 停止派发新任务，终止本次调用的工作进程并清理其容器。
这一恢复机制只协调本机任务。

<!-- section:quality-and-verification -->
### 质量标准与验证

这里的“正对照”是参考实现，“负对照”是空实现等已知不满足任务的提交。
检查两者的得分，可以确认评分器既接受参考答案，也能识别这些错误实现。
下表中的 gold 和 rerun 指参考解的两次运行，dummy 指简单错误提交。

<!-- generated:quality-table -->
| 要求 | `reverse` | `forward` |
| --- | --- | --- |
| 最少测试数 | 200 项通过验证的计分测试，覆盖 8 类行为 | 实际运行 20 项原库测试，通过率至少 90% |
| 其他检查 | 重复运行参考程序、检查断言，并验证 8 种简单错误程序 | Python 测试覆盖率至少 50%；完整描述必需 API；规格说明至少 600 词 |
| 完整认证 | gold 和 rerun 得分为 1；dummy 低于 1；原样复制参考程序的提交被拒绝 | 离线 gold 和 rerun 完成全部预期测试且得分至少 0.90；空实现低于 0.90 |
<!-- endgenerated:quality-table -->

<!-- section:reverse-gates -->
#### Reverse 门槛
<!-- generated:reverse-gates -->
- 至少 **200 项通过验证的计分测试**，覆盖 **8 类行为**。
- 每项生成测试都必须在参考程序及其重复运行中通过，拒绝 8 种固定的简单错误程序，
  并通过断言检查和测试执行器检查。
- 在隔离环境中运行任务自带的评分器时，两次参考运行必须按完整的预期测试数得 **1 分**。
  dummy 得分必须低于 1；评分器还必须拒绝原样复制参考程序的提交。
- 参考程序必须是受支持的原生 ELF 可执行文件。Harbor 检查参考服务的隔离，
  并确认其在完整测试集上的行为与直接执行一致。ProgramBench 原生输出还会检查自身镜像的隔离。
  解释型入口暂不允许 promote。

`[tests].semantic_review = true` 可增加模型对测试含义的审查，会增加模型调用和验收条件，
**默认关闭**。测试数量和类别标签本身不能证明所有相关行为都已覆盖。
<!-- endgenerated:reverse-gates -->
<!-- section:forward-gates -->
#### Forward 门槛
<!-- generated:forward-gates -->
- 实际运行至少 **20 项原库测试**，原实现的通过率至少 **90%**。
- Python 测试覆盖率至少 **50%**；该指标不适用于所有语言。
- 规格需描述测试直接使用的 API，以及测试间接执行到的核心功能，包括导入路径和函数签名。
  必需章节和源码泄露检查均须通过，规格至少 **600 词**。
- 在最终离线环境中，两次参考运行都需完成全部预期测试且得分至少 **0.90**；
  空实现得分必须**低于 0.90**。
- 隔离检查会查找隐藏文件、Git 对象和已安装的原实现副本；得分和指标会根据原始测试输出重新计算。

空实现检查针对任务总分，部分测试仍可能通过，也不要求空实现得零分。
评分分母取生成时记录的预期测试数与实际 passed + failed + errors 数量中的较大值，
避免因测试未执行完整而缩小分母。
<!-- endgenerated:forward-gates -->

完整验证还会在挂载隐藏测试和参考答案之前，以任务声明的运行用户检查最终 agent 镜像中
是否有可读的目标实现。检查使用包／vendor 元数据和生成时保存的私有源码指纹，覆盖额外
虚拟环境及可读的包归档。确认存在副本时拒绝发布；检查本身不会删除依赖或改变工具链，
无关依赖和公开骨架仍可使用。

扫描预算为 120 秒，文件与归档读取也有上限。归属不明、孤立代码匹配、不可读文件、
元数据解析失败及超出扫描限制只产生诊断。`target-source-audit.log` 和 consumer 的
`result.json` 保存命中证据、运行时路径及扫描覆盖情况；没有原始源码清单的历史任务会
标记覆盖不完整。gold／rerun 中疑似环境错误的日志片段也只用于诊断，仍按原有 reward
门槛和完整性要求验收。认证范围是生成的任务镜像，推理脚手架之后添加的软件不在该镜像
的认证范围内。

<!-- section:repeat-verification -->
#### 重复验证任务

```bash
programgen verify /path/to/task
programgen verify /path/to/task --level quality
programgen verify /path/to/task --level layout
```

默认 `full` 会检查文件结构与验证记录，并在隔离的 Docker 环境中运行评分器；只有该级别能完成任务认证。
`layout` 和 `quality` 只做部分检查，适合排查问题。构建或拉取镜像可能需要联网，评分过程离线运行。

`create` 和 `produce` 会执行质量规则，并要求完整认证。配置低于最低要求时会报错。
可选的模型审查是附加检查，不能替代必须执行的程序验证和记录核对。

<!-- section:use-and-extend-tasks -->
## 使用与扩展更多任务模式

<!-- section:agentic-training-handoff -->
### 通过 Harbor 收集轨迹

<!-- generated:harbor-runtime -->
两种模式的新任务均已包含 Harbor 运行配置，可直接通过 Harbor 收集 agent 推理轨迹与评分，用于 agentic 训练。

下面以 Docker 和 Compose、Terminus-2 及 Anthropic 模型为例：安装 Harbor 并配置模型凭据后，可运行 `harbor run -p /path/to/task -a terminus-2 -m anthropic/your-model`。请按实际环境替换任务路径、agent 和模型。

通过自定义模型网关调用模型时，此示例可追加 `--ak api_base=https://your-api.example`。`--ak` 用于向 agent 传参，`api_base` 指定模型 API 的基础地址，使请求发往你的网关。请替换为实际服务地址；使用服务商默认地址时可省略。其他 agent 的连接参数可能不同。
<!-- endgenerated:harbor-runtime -->

新任务的 `programgen.harbor-runtime.v2` 使用 Harbor 原生阶段网络策略：可信脚手架初始化可联网，
agent 与 verifier 阶段为 `no-network`（Harbor 会为容器内模型请求单独放行模型端点）。
Reverse 允许 Harbor 控制端以 root 安装工具和调整目录归属；模型仍以 `agent` 运行，保留
`no-new-privileges`、受限 capabilities 与独立 oracle。Forward 保留原有镜像用户和依赖约定，
移除 `NET_RAW`/`NET_ADMIN` 并启用 `no-new-privileges`，阻止 root 通过 socket mark 绕过出口代理。
旧 v1 任务继续按原隔离约定校验；本次更新不会自动改写或重新认证已发布任务。

Harbor 0.25 使用较慢的 HTTP 模型端点时，请参阅[代理超时部署修复](#排障)。

<!-- generated:lego-rl-training -->
[<img src="assets/legorl_emblem.png" alt="Lego-RL" width="32">](https://github.com/LegoX/Lego-RL) **使用 [Lego-RL](https://github.com/LegoX/Lego-RL) 训练。** ProgramGen 负责构建和认证任务；Lego-RL 通过 Harbor 执行任务、获取评分器奖励，并在 agent 的原生 harness 中进行在线 RL 训练。将生成的任务加入[训练索引](https://lego-rl.pages.dev/docs/data/task-index)，再按[训练指南](https://lego-rl.pages.dev/docs/training-run/training)配置 harness、模型与计算资源。
<!-- endgenerated:lego-rl-training -->

<!-- section:shared-pipeline-design -->
### 管线如何支持扩展

`ModeHandler` 定义模式特有的构建、生成、质量评估和输出；`CandidateFlow` 与
`RepairCoordinator` 安排共用阶段，并根据检查结果尝试修复；`production.py` 负责并发、认证，以及检查已有结果后继续运行。
现有 Reverse 的行为测试生成与 Forward 的规格说明生成，已经通过这组接口运行。

<!-- generated:extension-summary -->
现有管线可作为**跨语言重建、功能扩展、性能优化和有状态服务重建**的共同基础。开发者需要补充各自的任务逻辑和验证规则。这些是扩展方案，当前可用模式仍为 `reverse` 和 `forward`。
<!-- endgenerated:extension-summary -->

<!-- section:extension-directions -->
### 可扩展的任务方向

<!-- generated:extension-directions -->
| 任务方向 | 可以复用什么 | 还需要实现什么 |
| --- | --- | --- |
| **跨语言重建**：用另一语言实现库的选定 API | Reverse 参考执行与行为测试；Forward API 分析与规格编写 | 两种语言的测试驱动、行为等价检查、目标语言参考解，以及防止直接调用原库的检查 |
| **功能扩展**：在已有仓库中新增或恢复功能 | Forward 环境搭建与原库测试；共用修复和发布流程 | 仅移除选定功能，或实现新功能的参考解；检查目标行为、已有功能和兼容性 |
| **性能优化**：保持行为，改善速度或内存占用 | 参考正确性检查、重复运行与隔离验证 | 已证明可达的目标、隐藏测试负载和可靠测量；正确性通过后才计算性能奖励 |
| **有状态服务重建**：重建 API 及请求引起的状态变化 | 参考服务隔离、任务封装与认证流程 | HTTP／会话驱动，服务启动、重置、持久化和并发检查；先实现 API 验证，再按需增加 UI 检查 |
<!-- endgenerated:extension-directions -->

**先明确 agent 需要实现哪些功能。** 选定 API 或功能后，同时确定必要依赖、起始工程、
agent 可用的反馈和隐藏测试，就能设计从单一功能到跨模块集成的训练课程。
这适合成为多种模式共用的能力；当前尚无按功能选取任务的配置，
测试数量或文档长度预算不能替代它，详见[功能范围与难度](#功能范围与难度)。

建议先尝试跨语言重建或功能扩展，再逐步开发性能与服务任务。
每个方向都需要自己的质量规则和评分验证，并可复用并发、恢复与发布机制。
新增语言可使用语言适配器；服务协议可先增加驱动，需要不同的任务生成与验证流程时，再增加模式。

<!-- section:where-to-extend-the-project -->
### 核心源码结构

文件直接放在 `src/` 下，安装后的 Python 包名仍为 `programgen`。
建议先读 `pipeline.py`，再读 `modes/base.py` 和任一现有模式的 `mode.py`。

| `src/` 下的路径 | 职责 |
| --- | --- |
| `cli.py`、`config.py`、`models.py` | 命令、配置校验与共用数据结构 |
| `inventory/` | 仓库搜索、固定版本与输入分析 |
| `pipeline.py`、`production.py` | 共用生成与修复步骤；并发执行、认证和保存任务 |
| `modes/base.py`、`modes/registry.py` | 模式接口、注册与各模式的构建配置 |
| `modes/reverse/`、`modes/forward/` | 各模式的参考、测试、规格、环境与输出逻辑 |
| `agent/`、`resources/prompts/` | 模型会话、工具、重试与任务生成提示词 |
| `execution/` | 容器执行、运行环境选择、沙箱与阶段状态 |
| `artifacts/` | 任务格式、结果记录与参考服务 |
| `verification/` | 最低质量要求、生成记录、隔离检查和评分器运行 |

<!-- section:adding-a-mode -->
### 新增长程代码任务模式

这是**在源码层面的扩展**。目前公开 CLI、配置与认证器支持 `reverse` 和 `forward`；
只注册新 handler，还不能让 `create` 和 `produce` 完整支持新模式。

1. **先定义任务及其规则。** 明确 agent 要构建什么、能看到什么、起始环境、隐藏测试与参考答案。
   例如，只重建部分功能时，需列清这些功能并提供对应测试，再制定可检查的通过条件和错误对照。
2. **实现模式。** 在 `modes/` 下添加模块，实现 `ModeHandler` 的 `check_buildability`、
   `promote`、`evaluate_quality`、`publish`；必要时覆盖 `static_check`。
   现有模式使用 `TaskMode` 适配器，将工作拆成参考、测试、规格、环境和输出等钩子。
   质量评估应说明失败能否修复，以便共用修复流程决定继续尝试还是结束。
3. **接入配置与输入。** 在 `modes/registry.py` 注册 handler，必要时提供构建配置工厂。
   扩展 `modes/__init__.py`、CLI／配置和候选检查中允许的模式，并添加有注释的预设。
   检查 `production.py` 的分模式配置及输出校验；新增子包还需加入
   `pyproject.toml` 显式列出的安装包清单。
4. **接入认证。** 定义输出文件结构，以及如何记录生成结果，包括 `CandidateFlow.publish` 中按模式处理的部分。
   扩展 `verification/`，使其识别新任务、检查对应质量规则，并在隔离环境中运行评分器。
   保留产物哈希、发布记录和恢复时的重新校验。handler 的 `publish` 返回成功，本身不等于生产认证通过。
5. **验证完整流程。** 检查无效输入、不满足任务要求、修复、隔离、参考／错误对照，以及过期状态是否被正确拒绝。
   从安装包分别运行 `create` 生成新任务、`produce` 批量生成，要求完整认证通过且写入
   `promoted.jsonl`。重复批量命令确认恢复有效，并运行现有 Reverse／Forward 回归用例。

如果只是为现有任务方向增加一种语言，通常应扩展该模式的仓库分析、构建与测试结果处理、运行环境适配，
不必新增模式。开发与验收方法见 [CONTRIBUTING.md](../CONTRIBUTING.md)。

<!-- section:troubleshooting -->
## 排障

| 现象 | 检查方法 |
| --- | --- |
| 无法克隆 ProgramGen | GitHub 仓库权限和本机 Git 认证 |
| Docker 启动预检查失败 | Docker 服务是否运行、当前用户是否有权限；reverse 是否已构建配置的工具链镜像 |
| 缺少 `tmux` 或 `asciinema` | 用当前 Dockerfile 重建 Reverse 工具链镜像。Forward 在构建离线推理镜像时自动安装这些工具；旧任务需用当前版本重新生成。 |
| 模型请求失败 | Messages／工具调用支持、准确模型名、服务地址、凭证变量和认证方式 |
| `--check` 通过但生成失败 | 配置检查不会实际使用 Docker、网络或模型服务 |
| 不支持的运行时／构建系统 | 核对语言支持表和仓库指定的版本，检查是否存在不兼容的依赖 |
| 构建未通过 | 检查构建日志、执行目标和缺失前置条件；必要时选择兼容输入 |
| 质量检查未通过 | 查看保留的质量报告，修复仍需满足相同门槛 |
| 完整验证失败 | 打开报告给出的验证记录目录，查看评分器日志、指标和隔离检查结果 |
| API 过载或内存不足 | 降低 `workers`、forward 的 `capability_workers`，调整运行时资源限制 |
| 没有 promoted 任务 | 查看汇总和 `failed.jsonl`，正常拒绝不等于任务生成成功 |
| 批次中断 | 恢复服务／资源后，再次运行相同命令，并确保恢复功能已开启 |

反馈问题时请保留运行日志中给出的工作目录，并附上模式、commit、执行命令、已移除凭证的配置和相关日志。

**Harbor 0.25 的 HTTP 模型端点。** 该版本 Docker 出口代理默认只等待 HTTP 响应头
15 秒，可能截断较慢的模型调用。已通过延迟响应对照测试验证，可仅将 GOST 的
`readTimeout` 改为 `1h`，保持网络白名单和隔离规则不变。在安装 Harbor 的 Python
环境中，从本仓库根目录执行：

```bash
PROGRAMGEN_HARBOR_SITE_PACKAGES=$(python -c 'import pathlib, harbor; print(pathlib.Path(harbor.__file__).parent.parent)')
patch --forward -p0 -d "$PROGRAMGEN_HARBOR_SITE_PACKAGES" < tools/harbor-http-timeout.patch
```

这是 Harbor 的部署配置修复，任务不会自动修改消费端环境。下一次运行由 Harbor
按配置内容重建代理镜像；模型客户端和 trial 自身的超时仍生效。该补丁针对已实测的
Harbor 0.25 原配置；若补丁不匹配，先检查版本和现有配置，不要强制覆盖。需要撤销时，
将同一命令中的 `--forward` 替换为 `-R`。升级 Harbor 后应重新核对配置。

<!-- section:glossary -->
### 术语

| 术语 | 含义 |
| --- | --- |
| 候选 | 构建和验收前的仓库与固定 commit |
| Reference / golden | 用于验证任务的原可执行程序或实现 |
| Oracle | reverse 的可查询参考服务，也泛指参考解 |
| Gold / rerun | 两次运行参考实现，用于检查得分和结果是否稳定 |
| Dummy / 空实现 | 故意不满足任务的提交，用作负对照 |
| 闭卷 | 解题环境不暴露目标实现或隐藏评分材料 |
| Promote / publish | 接受任务并写入本地认证结果，不会自动上传到外部托管服务 |
| Hard 分类 | 超出标准预算但保留全部要求的 Forward 任务，标记 `pool="hard"` |
| 证书／发布记录 | 完整验证的结果记录／将任务文件与验证结果关联的发布记录 |

ProgramGen 代码采用 [Apache-2.0](../LICENSE)；源仓库和第三方任务素材保留各自适用的许可证。
