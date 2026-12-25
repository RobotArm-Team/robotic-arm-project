-- =============================================================
-- 智能机械臂垃圾分拣管理系统 —— MySQL 8.0 建表脚本
-- 字符集 utf8mb4，时区 UTC，与 Java Instant 统一
-- =============================================================

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

-- -----------------------------------------------------------
-- 1. 分拣任务（核心业务表）
--    对应 domain.SortTask
-- -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS sort_task (
    task_id          VARCHAR(64)   NOT NULL COMMENT '全局唯一幂等任务标识',
    arm_id           VARCHAR(32)   NOT NULL DEFAULT 'arm_1' COMMENT '机械臂编号',
    x_mm             DOUBLE        NULL COMMENT '目标 X 坐标（毫米）',
    y_mm             DOUBLE        NULL COMMENT '目标 Y 坐标（毫米）',
    z_mm             DOUBLE        NULL COMMENT '目标 Z 坐标（毫米）',
    calibration_id   VARCHAR(64)   NULL COMMENT '本次任务使用的标定版本号',
    workspace_ok     TINYINT(1)    NULL COMMENT '目标点是否在工作区内（1=是 0=否）',
    bin_id           VARCHAR(64)   NULL COMMENT '投放料筐标识（bin_other / bin_recyclable ...）',
    timeout_ms       BIGINT        NULL COMMENT '任务超时时间（毫秒）',
    status           VARCHAR(32)   NOT NULL COMMENT '任务状态：RECEIVED/REJECTED/EXECUTING/RETRYING/SUCCEEDED/FAILED/SAFE_MODE',
    servo_state      VARCHAR(2048) NULL COMMENT '执行结束后舵机状态快照（JSON 字符串）',
    vision_verified  TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '是否经视觉复核',
    retry_count      INT           NOT NULL DEFAULT 0 COMMENT '已重试次数，上限 1',
    error_code       VARCHAR(64)   NULL COMMENT '失败/拒绝时的错误码',
    duration_ms      DOUBLE        NULL COMMENT '总耗时（毫秒）',
    created_at       DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '任务创建时间',
    updated_at       DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3) COMMENT '最后更新时间',
    source_label VARCHAR(64) NOT NULL DEFAULT '任务受理',
    PRIMARY KEY (task_id),
    KEY idx_sort_task_status    (status),
    KEY idx_sort_task_created_at (created_at),
    KEY idx_sort_task_bin        (bin_id),
    KEY idx_sort_task_arm_id    (arm_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='分拣任务';


-- -----------------------------------------------------------
-- 2. 视觉识别事件（YOLO 检测回写）
--    对应 domain.DetectionEvent
-- -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS detection_event (
    event_id     VARCHAR(64)   NOT NULL COMMENT '事件唯一 ID',
    task_id      VARCHAR(64)   NULL COMMENT '关联的分拣任务 ID（若未提交任务可为空）',
    frame_id     VARCHAR(64)   NULL COMMENT '摄像头帧唯一编号',
    class_id     VARCHAR(32)   NOT NULL COMMENT '垃圾类别：recyclable/hazardous/kitchen/other',
    confidence   DOUBLE        NULL COMMENT '置信度 0~1',
    bbox_px      VARCHAR(128)  NULL COMMENT '边界框 [x,y,w,h] 字符串（像素）',
    center_px    VARCHAR(64)   NULL COMMENT '中心点 [x,y] 字符串（像素）',
    inference_ms DOUBLE        NULL COMMENT 'YOLO 推理耗时（毫秒）',
    captured_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '识别时间',
    PRIMARY KEY (event_id),
    KEY idx_detection_task      (task_id),
    KEY idx_detection_class     (class_id),
    KEY idx_detection_captured  (captured_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='视觉识别事件';


-- -----------------------------------------------------------
-- 3. 机械臂执行记录（可一条任务多次执行/重试）
--    对应 domain.ArmExecution
-- -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS arm_execution (
    execution_id VARCHAR(64)   NOT NULL COMMENT '执行记录唯一 ID',
    task_id      VARCHAR(64)   NOT NULL COMMENT '关联的分拣任务 ID',
    status       VARCHAR(32)   NOT NULL COMMENT '单次执行状态：SUCCESS/FAILED/TIMEOUT/ABORTED',
    servo_state  VARCHAR(2048) NULL COMMENT '本次执行结束后舵机状态快照（JSON 字符串）',
    duration_ms  DOUBLE        NULL COMMENT '本次执行耗时（毫秒）',
    error_code   VARCHAR(64)   NULL COMMENT '失败时的错误码',
    recorded_at  DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '记录时间',
    x_mm DOUBLE, y_mm DOUBLE, target_pose JSON,
    PRIMARY KEY (execution_id),
    KEY idx_arm_execution_task (task_id),
    KEY idx_arm_execution_time (recorded_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='机械臂执行记录';


-- -----------------------------------------------------------
-- 4. 异常事件（F4 可观测性需求）
--    对应 domain.ExceptionEvent
-- -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS exception_event (
    exception_id   VARCHAR(64)   NOT NULL COMMENT '异常唯一 ID',
    task_id        VARCHAR(64)   NULL COMMENT '关联的分拣任务 ID',
    exception_type VARCHAR(32)   NOT NULL COMMENT '异常类型：LOW_CONFIDENCE/OUT_OF_BOUNDS/ARM_TIMEOUT/GRAB_FAILED/SERVICE_UNAVAILABLE',
    module         VARCHAR(32)   NOT NULL COMMENT '发生模块：vision/control/robot_agent/api',
    occurred_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '发生时间',
    message        VARCHAR(512)  NOT NULL COMMENT '可读描述',
    retried        TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '是否已触发重试',
    final_result   VARCHAR(32)   NOT NULL COMMENT '最终结果：RECOVERED/PROPAGATED/SAFE_MODE',
    PRIMARY KEY (exception_id),
    KEY idx_exception_task      (task_id),
    KEY idx_exception_type      (exception_type),
    KEY idx_exception_module    (module),
    KEY idx_exception_occurred  (occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='异常事件';


-- -----------------------------------------------------------
-- 5. 系统状态（单行表，id 固定为 1）
--    对应 domain.SystemStatus
-- -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS system_status (
    id            BIGINT        NOT NULL COMMENT '固定主键，只有 1 行：id = 1',
    status        VARCHAR(32)   NOT NULL COMMENT '系统状态：READY/BUSY/SAFE_MODE/OFFLINE',
    arm_state     VARCHAR(32)   NOT NULL COMMENT '机械臂状态：IDLE/STOPPED/RUNNING/BUSY/HOME',
    estop_active  TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '急停是否触发（1=触发）',
    fault_cleared TINYINT(1)    NOT NULL DEFAULT 1 COMMENT '故障是否已清除（1=已清除）',
    updated_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3) COMMENT '最后更新时间',
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='系统状态（单行配置）';


-- -----------------------------------------------------------
-- 6. 语音识别命令日志（新增）
--    对应 api/openapi.yaml 中的 VoiceCommand schema
-- -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS voice_command (
    command_id    VARCHAR(64)   NOT NULL COMMENT '命令唯一 ID',
    text          VARCHAR(256)  NOT NULL COMMENT '识别文本',
    confidence    DOUBLE        NULL COMMENT '置信度 0~1',
    captured_at   DATETIME(3)   NOT NULL COMMENT '识别时间',
    latency_ms    DOUBLE        NOT NULL COMMENT '语音服务总耗时（毫秒）',
    is_command    TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '是否为预定义命令词（1=是）',
    PRIMARY KEY (command_id),
    KEY idx_voice_captured (captured_at),
    KEY idx_voice_command  (is_command)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='语音识别命令日志';


-- -----------------------------------------------------------
-- 7. 手势识别事件日志（新增）
--    对应 api/openapi.yaml 中的 GestureEvent schema
-- -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS gesture_event (
    event_id      VARCHAR(64)   NOT NULL COMMENT '事件唯一 ID',
    gesture_type  VARCHAR(32)   NOT NULL COMMENT '手势类型：FIST/OPEN/POINT/THUMBS_UP ...',
    gesture_code  INT           NOT NULL COMMENT '稳定整数编号（0~7），与 src/gesture/gesture_command.py 一致',
    confidence    DOUBLE        NULL COMMENT '置信度 0~1',
    captured_at   DATETIME(3)   NOT NULL COMMENT '识别时间',
    latency_ms    DOUBLE        NOT NULL COMMENT '识别耗时（毫秒）',
    control_linked TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否联动机械臂执行了动作',
    PRIMARY KEY (event_id),
    KEY idx_gesture_captured (captured_at),
    KEY idx_gesture_type     (gesture_type),
    KEY idx_gesture_code     (gesture_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='手势识别事件日志';


-- -----------------------------------------------------------
-- 8. 垃圾箱/料筐配置表（新增，可配置）
--    支撑前端"垃圾分拣"视图的类别 → 料筐映射
-- -----------------------------------------------------------
CREATE TABLE IF NOT EXISTS bin_config (
    bin_id        VARCHAR(64)   NOT NULL COMMENT '料筐唯一 ID',
    class_id      VARCHAR(32)   NOT NULL COMMENT '绑定的垃圾类别',
    bin_label     VARCHAR(64)   NOT NULL COMMENT '显示名：其他/可回收物/有害/厨余',
    fill_level    INT           NULL COMMENT '当前填充率 0~100',
    max_capacity  INT           NOT NULL DEFAULT 100 COMMENT '最大容量百分比上限',
    updated_at    DATETIME(3)   NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (bin_id),
    UNIQUE KEY uk_bin_class (class_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='垃圾箱/料筐配置';


SET FOREIGN_KEY_CHECKS = 1;

ALTER TABLE arm_execution ADD FOREIGN KEY (task_id) REFERENCES sort_task(task_id);

ALTER TABLE exception_event ADD FOREIGN KEY (task_id) REFERENCES sort_task(task_id);

ALTER TABLE detection_event ADD FOREIGN KEY (task_id) REFERENCES sort_task(task_id);

ALTER TABLE detection_event ADD CHECK (confidence BETWEEN 0 AND 1);
ALTER TABLE bin_config ADD CHECK (fill_level BETWEEN 0 AND max_capacity);
INSERT INTO bin_config(bin_id,class_id,bin_label) VALUES
('bin_recyclable','recyclable','可回收物'),('bin_hazardous','hazardous','有害垃圾'),
('bin_other','other','其他垃圾'),('bin_kitchen','kitchen','厨余垃圾');
INSERT INTO system_status(id,status,arm_state) VALUES (1,'READY','IDLE');
CREATE TABLE device_sync (
 arm_id VARCHAR(32) PRIMARY KEY, log_offset BIGINT NOT NULL,
 last_seen DATETIME(3) NOT NULL, busy BOOLEAN NOT NULL, camera VARCHAR(24), recognition BOOLEAN, dry_run BOOLEAN NOT NULL
);
