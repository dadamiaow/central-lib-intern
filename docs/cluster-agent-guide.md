# zqyc-4090-dev 集群：给 agent 的说明

> 版本：2026-11-18。本文写给替用户在集群上干活的 AI agent（编码助手、自动化脚本）。
>
> 用法：把本文放进项目的 CLAUDE.md / AGENTS.md，或在会话开头让 agent 读一遍。
>
> 人看的完整版是《GPU 集群使用指南》；节点上的规范与模板在 `/usr/local/share/cluster-set/`。

## 1. 你在哪

- 集群有两台机器：node-a、node-b，各 8 张 RTX 4090（24 GB）、120 线程、内存约 210 / 230 GB，Ubuntu 22.04。
- 你只可能在 node-a 的登录会话里（用户 `ssh <账号>@node-a` 进来的 shell）。node-b 不能登录，只能通过 Slurm 作业用到。
- 登录会话是受限的：
  - 没有 GPU，`nvidia-smi` 报错是正常的，不要当成故障去修。
  - 内存上限 12 GB（超过 8 GB 变慢），到上限时进程被直接杀掉，没有任何提示。编辑器远程服务和你自己的进程都算在内。
  - CPU 是所有人共用的 8 个线程。
- 没有 sudo。需要管理员权限的事，告诉用户去找管理员，不要尝试绕过。
- 调度器是 Slurm 26.05.5。没指定节点的作业优先排到 node-b，放不下才排到 node-a。所以作业必须在两台机器上都能跑。

## 2. 必须遵守的规则

1. 计算一律进 Slurm 作业。训练、推理、构建镜像、解压大包、跑测试集、大批量数据处理，都用 `sbatch` 或 `srun`，不要在登录会话里直接跑。登录会话只做：编辑文件、git、提交和查询作业、看日志。
2. 作业用到的文件全部放在 `~/work` 下。源码、镜像、输入、输出、作业脚本、日志都在这里。`~` 和 `/scratch` 每台机器各一份，作业在另一台机器上看不到。
3. 在 `~/work`（或其子目录）下提交作业。日志写在提交目录；在 `~` 下提交而作业排到 node-b，日志就落在登不上的机器上。
4. 资源写明、按需申请。不写时只有 1 核、2 GB 内存、没有 GPU。用完释放：交互作业 `exit`，不要的作业 `scancel`。只取消你自己这次交的作业，按作业号取消；不要 `scancel -u $USER`，用户可能有别的作业在跑。
5. 不要动别人的东西。别人的作业、别人的目录、项目组的 `released/` 目录都不碰。
6. 不要把令牌、密码、私钥写进作业脚本、日志或 `~/work`。
7. 不要在登录会话里对大目录做全量遍历（对整个 `~/work` 跑 `find`、`du -a`、`grep -r`、`ls -R`）。`~/work` 在 node-a 上是经网络访问的，遍历几十万个文件很慢，还会拖慢别人。限定到具体子目录，或者放进作业里做。
8. 删除前先看清路径。`~/work` 不备份，删了找不回。

## 3. 目录

| 路径 | 两台机器同一份 | 备份 | 上限 | 用途 |
|---|---|---|---|---|
| `~/work` → `/srv/workspace/users/<用户>` | 是 | 不备份 | 按人设定，默认 500G | 作业用到的一切 |
| `~/backup` → `/srv/workspace/backup/<用户>` | 是 | 系统每晚 02:00 自动备份，留 14 天 | 按人设定，默认 200G | 丢了没法重来的结果与数据 |
| `~`（`/home/<用户>`） | 否 | 不备份 | 软 20G / 硬 30G，每台机器各算 | 只放配置 |
| `/scratch/$USER` | 否 | 不备份 | 每台 500G，所有人共用 | 本机 NVMe，临时数据，用完自己删 |
| 作业里的 `/tmp`、`/dev/shm` | 否，每个作业私有 | — | — | 作业结束自动删除；`/dev/shm` 算作业内存 |
| 登录会话里的 `/tmp` | 否 | — | 算进系统盘配额 | 尽量不用 |
| `/srv/workspace/abycloud-design/released/` | 是 | — | — | 已发布的工具镜像，只读 |

要点：

- 备份由系统自动做：`~/backup` 里的文件每晚被复制一份到另一台机器的备份盘，留 14 天。不要自己再写备份脚本、定时任务或往别处同步；要保住的文件只需放进（`cp`/`rsync` 到）`~/backup`。备份是多一份副本，不会腾出共享盘空间，文件仍占 `~/backup` 的上限。恢复要找管理员。
- `~/work`、`~/backup` 是符号链接。脚本里要比较路径时先 `readlink -f`。
- `~/work` 与 `~/backup` 之间复制用 `cp` 或 `rsync`，不要 `mv`（跨配额区，`mv` 会报错或退化成先复制后删除）。
- 上限按人设定，不要假定是默认值。动手写大量数据前先看：`df -h ~/work ~/backup`（显示的是这个目录的上限与剩余，不是整块盘）。
- 共享盘目录到上限时报 `No space left on device`。在 node-a 上这个报错常常到关闭文件时才出现，文件看起来大小正常但末尾没有存下来：见到这个报错，当时正在写的文件都要重新生成，不要当作已写完。
- 系统盘（`~`、登录会话的 `/tmp`）到上限时报 `Disk quota exceeded`。查看：`xfs_quota -c 'quota -h' /`。
- 缓存：登录后 `HF_HOME`、`PIP_CACHE_DIR`、`TORCH_HOME`、`UV_CACHE_DIR` 默认指向 `~/work/.cache/…`，`sbatch`、`srun` 会带进作业。不要把它们改回家目录。
- 大量小文件、反复读的数据不要直接在 `~/work` 上读写，用第 5 节的本机版模板。

## 4. 软件环境

- 节点上有：Apptainer 1.5.5、Git 2.34、Python 3.10.12（没有 pip）、GCC 11.4、Make、tmux。没有 conda、Docker、CMake、module。
- 不要尝试在节点上装软件或建虚拟环境到家目录。项目的运行环境做成 Apptainer 镜像（SIF），放在 `~/work/sif/`。
- 构建镜像要在作业里做：

  ```bash
  cd ~/work
  sbatch /usr/local/share/cluster-set/build-template.sbatch ~/work/<项目>/<名字>.def
  # 产物：~/work/sif/<名字>.sif，日志末尾有 sha256
  ```

- 直连 Docker Hub 不通。`.def` 里的基础镜像写镜像站前缀，官方镜像再加 `library/`：

  ```text
  Bootstrap: docker
  From: docker.m.daocloud.io/library/ubuntu:22.04
  ```

- 其他外网资源下载不动时不要反复重试，告诉用户。

## 5. 提交作业

从模板开始改，不要从零写：

| 模板（在 `/usr/local/share/cluster-set/`） | 何时用 |
|---|---|
| `job-template.sbatch` | 一般作业 |
| `job-template-local.sbatch` | 小文件多、或反复读同一批输入：先把输入拷到本机盘，结束时把结果拷回 `~/work` |
| `build-template.sbatch` | 构建镜像 |

```bash
cd ~/work/<项目>
cp /usr/local/share/cluster-set/job-template.sbatch my-job.sbatch
# 改：顶部 #SBATCH 的资源；SRC、SIF、INPUTS 三个变量；最后一行命令
sbatch --parsable my-job.sbatch      # 输出作业号，记下来
```

资源参数：

```bash
#SBATCH --partition=compute      # debug（默认）：最长 2 小时，不写 --time 是 30 分钟
                                 # compute：最长 7 天，不写 --time 是 1 天
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G                # 不写是每核 2 GB
#SBATCH --gres=gpu:1             # 不写就没有 GPU
#SBATCH --time=04:00:00
#SBATCH --output=%x-%j.log
```

模板里的容器只看得到五个目录，程序里的路径按这个写：

| 容器内 | 对应 | 读写 |
|---|---|---|
| `/src` | `SRC`，源码 | 只读 |
| `/inputs` | `INPUTS` | 只读 |
| `/output` | `~/work/results/<作业名>-<作业号>` | 可写，结果放这里 |
| `/cache` | 本机临时目录 | 可写，作业结束即删 |
| `/tmp` | 本机临时目录 | 可写，作业结束即删 |

- 镜像只读，家目录不挂进去，宿主机的环境变量不带进容器。要传变量用 `APPTAINERENV_<名字>`，例如 `export APPTAINERENV_HF_HOME=/cache/hf`。
- “镜像能起，一写文件就报只读或权限错误” = 程序在往这五个目录以外写。
- 模板会在日志开头记下源码的 git commit 和镜像的 sha256。日志里出现 `DIRTY` 表示有未提交的改动：正式的结果先提交代码再跑。
- 作业开始运行时才读源码，不是提交时。排队期间还要改代码的，先做快照并让 `SRC` 指向它：

  ```bash
  mkdir -p ~/work/snapshots/<名字>
  git -C ~/work/<项目> archive HEAD | tar -x -C ~/work/snapshots/<名字>/
  git -C ~/work/<项目> rev-parse HEAD > ~/work/snapshots/<名字>/.commit
  ```

- 自己写脚本而不用模板时：登录会话的 `APPTAINER_TMPDIR`、`APPTAINER_CACHEDIR` 会被带进作业，在另一台机器上可能不存在，要在脚本里重新设；apptainer 要加 `--nv` 才有 GPU。
- 批量任务用数组作业并限制并发，不要循环交几百个单独的作业：`sbatch --array=0-499%8 …`。目前没有按人的 GPU 额度，一共 16 张卡，不要一次占满。
- 确实必须在 node-a 上跑的作业加 `--nodelist=node-a`。
- 时间到了作业会被强制结束。长任务要定期存检查点。

需要交互环境时（调试、看 GPU），不要用会一直占着终端的 `idev`，用一次性的 `srun`：

```bash
srun -p debug --gres=gpu:1 --cpus-per-task=4 --mem=16G --time=00:30:00 <命令>
```

## 6. 查作业

```bash
squeue -u $USER                      # 排队中、运行中的作业；跑完的不在里面
squeue -j <作业号> -h -o '%T %r'      # 一个作业的状态与排队原因
sacct -j <作业号> -X -n -o JobID,State,ExitCode,Elapsed,NodeList      # 结束后的状态
sacct -j <作业号> --format=JobID,State,ExitCode,Elapsed,MaxRSS,ReqMem,AllocTRES%45
scancel <作业号>
```

- 等作业结束：隔 30 秒以上查一次 `squeue -j` 或 `sacct -j`，不要用紧密的循环。
- State：`COMPLETED` 正常；`FAILED` 程序非零退出；`TIMEOUT` 超过 `--time`；`OUT_OF_MEMORY` 内存超过申请量；`CANCELLED` 被取消。
- 内存峰值 `MaxRSS` 在 `<作业号>.batch` 那一行（带 `-X` 时看不到）。
- 失败原因在作业自己的日志里：提交目录下的 `<作业名>-<作业号>.log`。
- 进到运行中的作业里看（不另占资源，能看到作业私有的 `/tmp`）：`srun --jobid=<作业号> --overlap --pty bash`。
- 看 node-b 本机盘上留下的东西：`srun -p debug -w node-b <命令>`，例如 `srun -p debug -w node-b ls /scratch/$USER`。

## 7. 常见现象

| 现象 | 原因 | 处理 |
|---|---|---|
| 登录会话里 `nvidia-smi` 报错 | 登录会话没有 GPU | 放进作业 |
| 登录会话里进程无提示消失 | 内存到 12 GB 上限 | 放进作业 |
| 作业找不到文件，或时好时坏 | 文件在 `~` 或 `/scratch`，作业在另一台机器 | 全部放 `~/work` |
| 提交后找不到日志 | 不在 `~/work` 下提交 | `cd ~/work` 再交 |
| `torch.cuda.is_available()` 为 False | 没写 `--gres=gpu:N`，或没加 `--nv` | 补上 |
| 日志里有 oom / Killed | 内存超过申请量 | 加大 `--mem` |
| `No space left on device` | 共享盘上你的目录到上限 | `df -h ~/work ~/backup`；清理后重新生成当时在写的文件 |
| `Disk quota exceeded` | 系统盘配额到上限 | `xfs_quota -c 'quota -h' /`；清理 `~`、`/tmp` |
| 拉不到基础镜像 | 直连 Docker Hub 不通 | `From:` 写镜像站前缀 |
| 作业一直 PENDING | 看 `squeue` 的原因列：Resources/Priority 是在排队；JobArrayTaskLimit 是数组并发上限；分区 DRAIN/DOWN 是维护中 | 排队就等；维护中告诉用户 |

## 8. 遇到这些情况停下来问用户

- 需要 sudo、需要装系统软件、需要加组或调高上限。
- 要删除或覆盖不是你这次任务生成的文件，尤其是 `~/backup` 和 `results/` 下的。
- 要取消不是你这次任务提交的作业。
- 一次要申请超过 4 张 GPU，或单个作业超过 1 天。
- 目录快到上限，需要决定删什么。
- 外网资源下载失败，或分区处于维护状态。