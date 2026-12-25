# 机械臂分拣实机看板

## 启动

本机使用 MySQL 8 的 robotic_arm_live。保留原 robotic_arm 和 H2 文件，实机库不运行演示种子。先启动 MySQL80，再分别在两个 PowerShell 窗口运行以下命令。

```powershell
Set-Location D:\zhouwushixun\robotic-arm-project\src\backend
.\mvnw.cmd spring-boot:run
```

```powershell
Set-Location D:\zhouwushixun\robotic-arm-project\src\web
node server.mjs
```

访问 [看板](http://localhost:5173/) 和 [API 文档](http://localhost:8080/swagger-ui.html)。Node 将 /api 转给 8080。Java 每次启动从工作目录读取 .arm-db.properties，或从项目根目录读取 src/backend/.arm-db.properties。该文件已忽略，不要提交、打包或截图。原 mysql 配置使用 MYSQL_PASSWORD 环境变量。实机看板需要 live 配置。

迁移到另一台开发机时，先用管理员建立 UTF8MB4 的空库 robotic_arm_live 和本机专用用户 arm_dashboard，仅在该库授予 SELECT、INSERT、UPDATE、DELETE、CREATE、ALTER、INDEX、REFERENCES。将以下配置保存为 src/backend/.arm-db.properties，替换密码。Flyway 自动运行 db/migration/live 下的迁移。后续变更请新增版本文件。

```properties
spring.profiles.active=live
spring.datasource.username=arm_dashboard
spring.datasource.password=替换为本机专用密码
```

板端在原 robot_agent.py 同级新增 sort_feed.py，白区模块增加抓取前的目标日志和移走复核日志。板端独立部署时需同步这三处变更，保留现场配置和原有代理扩展。仅在设备空闲、无控制联动时维护。采集器只读 GET /sort-feed?after=字节偏移，绝不向控制端发动作请求。只在受信任的设备网络运行。

## 数据关系

| 表 | 记录粒度和约束 |
|---|---|
| sort_task | 手工请求或白区动作，每个 task_id 一行。连续分拣的一次启动计一次流程 |
| arm_execution | 每次抓取尝试一行，外键 task_id。XY 单位毫米，target_pose 是目标舵机角度。ATTEMPTED 表示已记录抓取请求，EMPTY 表示检测到空夹，REMOVED 表示复核已移走 |
| detection_event | 每个采样目标一行，约束置信度在 0 到 1 之间。抓取目标与对应执行共用标识并关联任务，预览采样无任务外键值 |
| exception_event | 控制异常按任务关联。板端同步中断可以没有任务，恢复后更新处理结果 |
| system_status | Java 软件门禁，独立于设备心跳。保留原急停与故障检查 |
| device_sync | 每台设备的已提交日志偏移、上次在线时间、忙碌状态、相机服务和识别状态 |
| bin_config | 四类料筐映射，class_id 唯一。没有满溢传感器读数时 fill_level 为空 |
| voice_command、gesture_event | 保留语音和手势扩展表。现有实时控制页继续使用设备服务，不灌入历史演示数据 |

## 查询与统计

- GET /api/v1/dashboard 支持 task 和 status，返回设备心跳、料筐、累计抓取次数、每日任务量和平均耗时、每日分类采样数、最近 100 条匹配执行明细及最近 5 条识别采样。明细时间和耗时属于整个流程，多个抓取行共享同一任务编号。
- GET /api/v1/exceptions 支持 day（yyyy-MM-dd）、type 和 task（任务编号或错误码片段），最多返回 500 条匹配。异常页卡片按当前返回集计算。
- GET /api/v1/statistics/summary 的完成率分母为全部任务。环图只统计已完成和失败的流程。软件受理不会直接驱动机械臂。视觉移走复核不能证明正确入桶。
- 日志按北京时间解析、UTC 入库，按北京时间分日。历史只导入明确记录为实机运行的白区单次、连续、剪刀手连续及逐层流程。动作开始时间与日志位置生成主键，执行按任务和尝试序号去重。同步事务同时提交数据和偏移。请保留追加式原日志，手工编辑或替换日志可能改变偏移。
- 在线预览按 10 秒时间窗最多采集一个有效画面的已确认目标，重复观察同一物体可能产生多个样本。另导入了现场留存的 152173、152188、152281 三帧，时间按本机文件保存时刻记录，标识以 archive- 开头。旧流程不反推类别、投放结果和移走状态。
- 板端采集轮询间隔 350 毫秒，监测页面轮询间隔 600 毫秒，网络和处理耗时另计。超过约 6 秒未更新心跳显示离线。设备操作、手势、语音与视觉保留独立刷新逻辑。
