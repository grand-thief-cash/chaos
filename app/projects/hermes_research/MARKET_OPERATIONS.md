# Hermes 美股归档接管

周期研究和美股共用 Engine 工作线程。注册的本地 Qwen 与工作台、周期执行共用 execution_gate。每轮最多处理一个新版本，遇到交互任务占用时延后重试。模型连接必须匹配既有本地地址和模型标识。禁止回退到其他供应商。原有周期任务的模型、配额、回调和存储策略保持独立。

## 部署

1. 先确认 Hermes 不在执行交互任务或周期主题。备份当前 compose 和版本路径，保留原始封存、agent 回执和两个存储桶。使用已有 Hermes 镜像。在目标主机以 machine 运行 deploy/scripts/prepare_hermes_market.py。该工具要求三个输入和状态目录均属于 1000:1000、同组只有部署用户。它将这三个顶层目录调为 0750，内部文件权限不变。专用私有配置复制到 docker_deploy/hermes/market/store.json，属主 root，模式 0400。轮换时同步更新私有副本并重建挂载，脚本遇到不一致会停止。
2. 在 docker_deploy/hermes/market 下创建 enabled 空文件，首轮保持 control/active 不存在。部署时 deploy_hermes.py 复用已有统一服务，加载新版本代码。启动时使用 0:1000 和 SETUID，随后主进程永久切换为 1000:1000，封存文件适配进程清除能力和环境变量。适配进程只响应内部套接字的固定请求，不能接收任意路径或执行命令，没有定时器、网络监听或模型凭据。执行日常容器管理命令时指定 --user 1000:1000。
3. 核对 /health/ready 中 us_research.state 为 standby，verified、notes、waiting 与预期一致。核对 /workbench/health、原有周期列表及其他容器。此时只读校验已存在对象，不执行研究或写入。确认本地模型可用后停止原独立实例，再创建 control/active 文件。无需重启即可在下次轮询切换。首次接管要求 ready、failed 为零、核验数量正确且旧回执未改动。确认后取消旧容器自动启动。
4. 忙时状态为 busy，待处理为 pending。retry 和 error 需要检查存储连接及权限。degraded 表示使用了规则回退。原有成功回执和已保存的降级附注不自动重写。只读回查可撤掉 active 后等待 standby，此操作会读取全部既有对象。

## 回退

先撤销 active 并等待 standby 或停止新实例，防止双写。恢复上一版本 compose，关闭 enabled，重建原 hermes，核验健康后恢复独立实例原有的重启策略并启动。仅在旧实例恢复后按需将三个顶层目录恢复为 0700。不要清理封存目录、回执或桶内对象。
