<div align="center">

<img src="docs/assets/mark.svg" alt="ProgramGen" width="120" height="120">

# ProgramGen

<!-- generated:slogan -->
**让 agent 完成长程编程任务：规模化的环境构建**
<!-- endgenerated:slogan -->

[论文](https://arxiv.org/abs/2612.03336) · [快速开始](#快速开始) · [任务示例](#任务示例) · [文档](https://programgen-public-docs.pages.dev/zh/) · [English](README.md)

</div>

<!-- project-intro -->
从真实仓库构建**高质量的长程代码任务**：Reverse 要求 agent 重现程序行为， Forward 要求 agent 根据规格重建仓库。通过认证的任务配套运行环境和隐藏评分器， 用于 **agentic 训练和评测**。
<!-- endproject-intro -->

<picture>
  <source media="(max-width: 600px)" srcset="docs/assets/programgen-overview-zh-mobile.svg">
  <img src="docs/assets/programgen-overview-zh.svg" alt="真实仓库通过 Reverse 或 Forward 模式生成配套说明、环境和隐藏测试的任务。" width="880">
</picture>

<!-- section:why-programgen -->
## 为什么使用 ProgramGen

<!-- generated:advantages -->
- **两种模式，一条管线。** Forward 和 Reverse 共用一条生成管线，添加新任务模式时也能复用。
- **长程任务经过验证。** 任务发布前必须通过严格的验收检查，你可以按需提高验收门槛。
- **批量生成成本更低。** 先筛掉无法构建的仓库，中断后从未完成的步骤继续，省去重复开销。
- **学到的能力可以迁移。** 从零构建软件的训练，也能提升修复缺陷、实现新功能和完成终端任务的表现。
<!-- endgenerated:advantages -->

<!-- generated:extension-intro -->
**复用管线，扩展自己的任务。** 新模式可以沿用环境构建、模型调用、修复、认证和并发生成流程。扩展方向与实现步骤见[使用与扩展更多任务模式](docs/zh-CN.md#使用与扩展更多任务模式)。
<!-- endgenerated:extension-intro -->

<!-- section:two-task-modes -->
## 两种任务模式

| | `reverse` | `forward` |
| --- | --- | --- |
| 任务目标 | 复现程序的外部行为 | 按规格说明把实现重新写出来 |
| 可用材料 | 使用文档，加一个黑盒参考接口 | 规格说明，以及去掉了实现代码的项目骨架 |
| 适用输入 | 带命令行界面的 Linux/x86_64 原生程序（须在支持范围内） | 测试能跑通的仓库（须在支持范围内） |
| 输出 | Harbor、ProgramBench 原生格式，或两者 | Harbor |
| 相关能力基准 | ProgramBench | NL2Repo |
| 实践入口 | [Reverse 配置](configs/reverse.toml) · [实践步骤](docs/zh-CN.md#生成-reverse-任务) | [Forward 配置](configs/forward.toml) · [快速开始](#快速开始) |

两种模式都使用 Docker 和 bubblewrap。Reverse 还需要受支持的原生参考程序、
本地工具链镜像和 Landlock ABI 3+；对应实践步骤包含准备方法。

Reverse Harbor 使用独立参考服务；Forward 解题时不提供参考查询。
两个 benchmark 名称用于说明相关能力，不是模式别名。[输入与语言支持](docs/zh-CN.md#输入仓库)。

<!-- generated:reverse-contract -->
**Reverse 要求独立实现程序。** Agent 根据配套文档和黑盒参考学习程序行为，可使用离线环境支持的语言。提交的源码须通过 `compile.sh` 构建 `/workspace/executable`，不能获取、复制或调用目标工具的已有实现来完成任务。
<!-- endgenerated:reverse-contract -->

<!-- generated:lego-rl-intro -->
[<img src="docs/assets/legorl_emblem.png" alt="Lego-RL" width="48">](https://github.com/LegoX/Lego-RL) **[Lego-RL](https://github.com/LegoX/Lego-RL)** · 我们团队的 agentic RL 框架，可在 agent 原生 harness 中，使用 ProgramGen 的 Harbor 任务、配套环境和评分器奖励进行在线训练。
<!-- endgenerated:lego-rl-intro -->

<a id="任务成品预览"></a>

<!-- section:task-previews -->
## 任务示例

<!-- generated:task-previews -->
| 模式／来源 | agent 要完成什么 | 任务说明 |
| --- | --- | --- |
| `reverse` · [1password/typeshare](https://github.com/1password/typeshare/tree/7d3189c9cbca0003ee69b0ef22dd08a7b1f0deb5) | 查询黑盒参考，从零重建 typeshare CLI，将 Rust 类型转换为其他语言的类型声明。 | [任务说明模板](docs/previews/reverse/instruction.md) |
| `forward` · [pallets/itsdangerous](https://github.com/pallets/itsdangerous/tree/672971d66a2ef9f85151e53283113f33d642dabd) | 根据规格从零重建 ItsDangerous，保持签名、验签和序列化 API 兼容。 | [instruction.md](docs/previews/forward/instruction.md) |

`reverse` 示例：262 项测试 · `forward` 示例：297 项测试

[查看任务内容](docs/zh-CN.md#任务示例)
<!-- endgenerated:task-previews -->

<!-- section:quickstart -->
## 快速开始

建议先尝试 **Forward / Python** 示例。需要 Linux/x86_64、Python 3.11+、Git、Docker（含 Compose）、
启用用户命名空间的 bubblewrap，以及支持 **Anthropic Messages 和工具调用**的模型服务。
生成会调用模型并构建容器。

仓库和网站目前需要访问权限：克隆仓库使用 GitHub 授权，访问网站使用已提供的登录信息。
按下文从源码安装。

### 1. 安装并准备工作目录

从准备存放 `ProgramGen/` 和 `programgen-work/` 的目录开始。
若尚未安装 bubblewrap，在 Ubuntu/Debian 上运行 `sudo apt-get install bubblewrap`，
并确认 `docker info` 成功。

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

继续使用早期版本的 Forward 预设时，请先[更新配置](docs/zh-CN.md#选择配置文件)。

### 2. 配置模型

在复制得到的 **`programgen-work/programgen.toml`** 中编辑以下字段，
保留预设的其余内容，包括 `[agent]` 中的其他参数。

<!-- generated:model-setup -->
```toml
[agent]
api_base_url = "https://your-api.example/v1"
model = "your-model"
# auth_scheme = "bearer"
```

远程服务请使用 HTTPS。HTTP 仅支持本机回环地址。
<!-- endgenerated:model-setup -->

在 shell 中设置模型服务密钥：

```bash
export ANTHROPIC_API_KEY=your-model-service-key
```

<details>
<summary>鉴权方式与 API 兼容性</summary>

模型名需与服务提供的名称完全一致。仅当网关要求时取消 `auth_scheme = "bearer"`
的注释；默认使用 `x-api-key`。

搜索或需要认证的 GitHub 访问还需要 `GITHUB_TOKEN`。
模型服务需要支持 Messages 协议和工具调用，仅支持 OpenAI Chat Completions 的接口无法直接使用。
[模型配置详情](docs/zh-CN.md#3-配置模型)。

</details>

### 3. 生成并查看结果

**当前目录：`programgen-work/`。** 以下固定输入曾生成过通过完整认证的任务。

```bash
programgen create --repo pallets/itsdangerous --check
programgen create --repo pallets/itsdangerous \
  --ref 672971d66a2ef9f85151e53283113f33d642dabd
```

`--check` 校验配置，不请求模型服务，也不检查 Docker。
实际生成成功后，标准输出包含以下字段（路径为示意，以本次打印的 `task_dir` 为准）：

<!-- generated:success-output -->
```json
{"certified": true, "mode": "forward", "status": "promoted", "task_dir": "tasks/.../harbor/pallets__itsdangerous.672971d"}
```
<!-- endgenerated:success-output -->

打开输出目录中的 `instruction.md` 查看任务目标；认证状态和产物路径以本次输出为准。

<details>
<summary>产物结构、认证记录与失败恢复</summary>

该任务目录中的核心文件：

<!-- generated:core-output -->
```text
TASK/                      # 命令打印的 task_dir
  instruction.md           # agent 的任务目标
  task.toml                # 资源与运行设置
  environment/             # 起始环境与构建材料
  tests/test.sh            # 隐藏评分入口
  solution/                # 私有参考材料
```
<!-- endgenerated:core-output -->

打开 `instruction.md` 查看任务目标；运行任务的 runner 需确保解题 agent 无法读取隐藏测试和参考解。
`create` 与 `produce` 都在输出根目录的 `promoted.jsonl` 中记录通过认证的任务。
**Promote 表示写入通过认证的本地产物，不会自动上传任务。** 请同时检查任务目录和认证状态。

生成通常需要数十分钟或更久，取决于仓库和服务。候选可能未通过质量检查。
保留 `.programgen/`，处理报告的问题，再给原生成命令加 `--resume` 继续。
[理解输出](docs/zh-CN.md#输出与恢复) · [生成 Reverse 任务](docs/zh-CN.md#生成-reverse-任务)。

</details>

<!-- section:from-one-task-to-a-dataset -->
## 从一个任务到一个数据集

在 `programgen-work/` 中，使用已配置的 Forward 预设：

```bash
cp ../ProgramGen/examples/candidate.jsonl candidates.jsonl
programgen produce --check
programgen produce
```

输入包含**每个模式十条候选**，配置文件决定处理哪个模式。
`[produce].workers` 控制本机同时生成的任务数。通过认证的任务记录在
`tasks/promoted.jsonl`；再次运行会检查已有结果，跳过完整的已认证任务，继续未完成的工作。

`programgen search` 发现新输入，并覆盖其配置指定的候选文件。
[较大的输入列表](examples/candidates.full.jsonl) 包含候选，不是已认证任务。
[搜索与批量生成](docs/zh-CN.md#批量生成)。

<!-- section:how-quality-is-checked -->
## 如何检查任务质量

<!-- generated:quality-summary -->
- **Reverse：** 用真实程序、重复运行和 8 种简单错误程序检验生成的测试；至少有 200 项计分测试，覆盖 8 类行为。
- **Forward：** 运行原库测试，检查规格和必需 API，再在最终环境中验证参考实现。
- 两种模式都检查源码隔离，并对参考解和错误提交进行评分，通过后才接受任务。
<!-- endgenerated:quality-summary -->

`create` 和 `produce` 均要求完整认证。[具体门槛及其含义](docs/zh-CN.md#质量标准与验证)。

<!-- section:use-generated-tasks -->
## 使用与扩展更多任务模式

<!-- generated:harbor-runtime -->
两种模式的新任务均已包含 Harbor 运行配置，可直接通过 Harbor 收集 agent 推理轨迹与评分，用于 agentic 训练。

下面以 Docker 和 Compose、Terminus-2 及 Anthropic 模型为例：安装 Harbor 并配置模型凭据后，可运行 `harbor run -p /path/to/task -a terminus-2 -m anthropic/your-model`。请按实际环境替换任务路径、agent 和模型。

通过自定义模型网关调用模型时，此示例可追加 `--ak api_base=https://your-api.example`。`--ak` 用于向 agent 传参，`api_base` 指定模型 API 的基础地址，使请求发往你的网关。请替换为实际服务地址；使用服务商默认地址时可省略。其他 agent 的连接参数可能不同。
<!-- endgenerated:harbor-runtime -->

<!-- generated:lego-rl-training -->
[<img src="docs/assets/legorl_emblem.png" alt="Lego-RL" width="32">](https://github.com/LegoX/Lego-RL) **使用 [Lego-RL](https://github.com/LegoX/Lego-RL) 训练。** ProgramGen 负责构建和认证任务；Lego-RL 通过 Harbor 执行任务、获取评分器奖励，并在 agent 的原生 harness 中进行在线 RL 训练。将生成的任务加入[训练索引](https://lego-rl.pages.dev/docs/data/task-index)，再按[训练指南](https://lego-rl.pages.dev/docs/training-run/training)配置 harness、模型与计算资源。
<!-- endgenerated:lego-rl-training -->

<!-- generated:extension-summary -->
现有管线可作为**跨语言重建、功能扩展、性能优化和有状态服务重建**的共同基础。开发者需要补充各自的任务逻辑和验证规则。这些是扩展方案，当前可用模式仍为 `reverse` 和 `forward`。
<!-- endgenerated:extension-summary -->

[扩展方向与实现要求](docs/zh-CN.md#可扩展的任务方向) · [核心结构与新增模式](docs/zh-CN.md#核心源码结构)。

<!-- section:supported-repositories-and-next-steps -->
## 支持范围与下一步

- **Reverse：** 支持符合条件的 Linux/x86_64 原生可执行文件，通常来自 Go、Rust 或 C/C++。解释型入口和私有运行时包不能 promote。Docker 主机需支持 Landlock ABI 3+（启用 Landlock 的 Linux 6.2+）。
- **Forward：** 提供 Python、Go、Rust、JavaScript、TypeScript、Java 和 C/C++ 适配。依赖、构建方式和测试方式仍需兼容；不保证任意仓库都能成功。
- [配置与预算](docs/zh-CN.md#配置与预算) · [排障](docs/zh-CN.md#排障) · [参与贡献](CONTRIBUTING.md)。

<!-- section:citation -->
## 引用

如果使用了 ProgramGen，请引用[我们的论文](https://arxiv.org/abs/2612.03336)：

```bibtex
@misc{xiong2026programgen,
      title={ProgramGen: Scalable Environment Construction for Long-Horizon Coding Agents},
      author={Conghao Xiong and Chaofan Tao and Jierun Chen and Yuxin Jiang and Ruoyu Wang and Sidi Yang and Xiao-Hui Li and Lifeng Shang and Hao Chen and Joseph J. Y. Sung and Haoli Bai and Irwin King},
      year={2026},
      eprint={2612.03336},
      archivePrefix={arXiv},
      primaryClass={cs.SE},
      url={https://arxiv.org/abs/2612.03336},
}
```

<!-- section:license -->
## 许可证

ProgramGen 自主代码采用 [Apache-2.0](LICENSE)。第三方代码、源仓库及任务素材
保留各自适用的许可证。
