-- =============================================================
-- 智能机械臂垃圾分拣管理系统 —— MySQL 种子数据
-- 执行完 V1__init_schema.sql 之后运行
-- 让前端看板（localhost:5173）打开即可看到真实数据
-- =============================================================

SET NAMES utf8mb4;

-- -----------------------------------------------------------
-- 系统状态（单行）
-- -----------------------------------------------------------
INSERT INTO system_status (id, status, arm_state, estop_active, fault_cleared, updated_at)
VALUES (1, 'READY', 'IDLE', 0, 1, NOW(3));


-- -----------------------------------------------------------
-- 料筐配置（4 类垃圾）
-- -----------------------------------------------------------
INSERT INTO bin_config (bin_id, class_id, bin_label, fill_level, max_capacity) VALUES
('bin_recyclable', 'recyclable', '可回收物', 32, 100),
('bin_hazardous',  'hazardous',  '有害垃圾',  18, 100),
('bin_kitchen',    'kitchen',    '厨余垃圾',  56, 100),
('bin_other',      'other',      '其他垃圾',  41, 100);


-- -----------------------------------------------------------
-- 分拣任务（覆盖 7 种状态，模拟真实运行 1 天）
-- -----------------------------------------------------------
INSERT INTO sort_task (task_id, arm_id, x_mm, y_mm, z_mm, calibration_id, workspace_ok,
                       bin_id, timeout_ms, status, servo_state, vision_verified, retry_count,
                       error_code, duration_ms, created_at, updated_at) VALUES
-- 成功的任务
('task-20261204-0001', 'arm_1',  120.5, -45.2, 320.0, 'calib-v3-20261201', 1, 'bin_recyclable', 8000, 'SUCCEEDED',
 '{"servo_1":1024,"servo_2":2048,"servo_3":1536,"servo_4":3072,"servo_5":4096,"servo_6":2560}',
 1, 0, NULL, 2340.5, DATE_SUB(NOW(3), INTERVAL 28 HOUR), DATE_SUB(NOW(3), INTERVAL 28 HOUR)),

('task-20261204-0002', 'arm_1',   98.3,  30.1, 305.5, 'calib-v3-20261201', 1, 'bin_kitchen',    8000, 'SUCCEEDED',
 '{"servo_1":1100,"servo_2":2100,"servo_3":1600,"servo_4":3100,"servo_5":4100,"servo_6":2600}',
 1, 0, NULL, 1980.2, DATE_SUB(NOW(3), INTERVAL 26 HOUR), DATE_SUB(NOW(3), INTERVAL 26 HOUR)),

('task-20261204-0003', 'arm_1', -150.0,  55.0, 310.0, 'calib-v3-20261201', 1, 'bin_hazardous',  8000, 'SUCCEEDED',
 '{"servo_1":980,"servo_2":2000,"servo_3":1500,"servo_4":3000,"servo_5":4000,"servo_6":2500}',
 1, 0, NULL, 2105.7, DATE_SUB(NOW(3), INTERVAL 24 HOUR), DATE_SUB(NOW(3), INTERVAL 24 HOUR)),

('task-20261204-0004', 'arm_1',  200.8, -80.5, 295.0, 'calib-v3-20261201', 1, 'bin_other',      8000, 'SUCCEEDED',
 '{"servo_1":1050,"servo_2":2080,"servo_3":1560,"servo_4":3050,"servo_5":4050,"servo_6":2580}',
 1, 0, NULL, 2450.1, DATE_SUB(NOW(3), INTERVAL 20 HOUR), DATE_SUB(NOW(3), INTERVAL 20 HOUR)),

('task-20261204-0005', 'arm_1',  -80.2, 120.3, 300.0, 'calib-v3-20261201', 1, 'bin_recyclable', 8000, 'SUCCEEDED',
 '{"servo_1":1024,"servo_2":2048,"servo_3":1536,"servo_4":3072,"servo_5":4096,"servo_6":2560}',
 1, 0, NULL, 2015.8, DATE_SUB(NOW(3), INTERVAL 18 HOUR), DATE_SUB(NOW(3), INTERVAL 18 HOUR)),

('task-20261204-0006', 'arm_1',   45.0, -20.0, 325.0, 'calib-v3-20261201', 1, 'bin_kitchen',    8000, 'SUCCEEDED',
 '{"servo_1":1080,"servo_2":2020,"servo_3":1540,"servo_4":3060,"servo_5":4080,"servo_6":2540}',
 1, 0, NULL, 1890.3, DATE_SUB(NOW(3), INTERVAL 15 HOUR), DATE_SUB(NOW(3), INTERVAL 15 HOUR)),

('task-20261204-0007', 'arm_1',  165.4,  10.2, 298.5, 'calib-v3-20261201', 1, 'bin_other',      8000, 'SUCCEEDED',
 '{"servo_1":1040,"servo_2":2060,"servo_3":1550,"servo_4":3080,"servo_5":4070,"servo_6":2550}',
 0, 0, NULL, 2210.0, DATE_SUB(NOW(3), INTERVAL 12 HOUR), DATE_SUB(NOW(3), INTERVAL 12 HOUR)),

-- 失败的任务
('task-20261204-0008', 'arm_1', -300.0, 200.0, 280.0, 'calib-v3-20261201', 0, 'bin_other',    8000, 'REJECTED',
 NULL, 0, 0, 'WORKSPACE_REJECTED', 0, DATE_SUB(NOW(3), INTERVAL 10 HOUR), DATE_SUB(NOW(3), INTERVAL 10 HOUR)),

('task-20261204-0009', 'arm_1',  110.0,  50.0, 310.0, 'calib-v3-20261201', 1, 'bin_recyclable', 8000, 'FAILED',
 '{"servo_1":1020,"servo_2":2040,"servo_3":1530,"servo_4":3060,"servo_5":4080,"servo_6":2550}',
 0, 1, 'ARM_TIMEOUT', 8100.0, DATE_SUB(NOW(3), INTERVAL 8 HOUR), DATE_SUB(NOW(3), INTERVAL 8 HOUR)),

('task-20261204-0010', 'arm_1',   75.0, -35.0, 305.0, 'calib-v3-20261201', 1, 'bin_kitchen',    8000, 'FAILED',
 '{"servo_1":1018,"servo_2":2038,"servo_3":1528,"servo_4":3058,"servo_5":4078,"servo_6":2538}',
 0, 0, 'GRAB_FAILED', 3200.5, DATE_SUB(NOW(3), INTERVAL 6 HOUR), DATE_SUB(NOW(3), INTERVAL 6 HOUR)),

('task-20261204-0011', 'arm_1',  130.5,  25.5, 315.0, 'calib-v3-20261201', 1, 'bin_hazardous',  8000, 'SAFE_MODE',
 NULL, 0, 0, 'SAFE_MODE_ACTIVE', 0, DATE_SUB(NOW(3), INTERVAL 4 HOUR), DATE_SUB(NOW(3), INTERVAL 4 HOUR)),

('task-20261204-0012', 'arm_1',   60.0, -10.0, 320.0, 'calib-v3-20261201', 1, 'bin_recyclable', 8000, 'RECEIVED',
 NULL, 0, 0, NULL, 0, DATE_SUB(NOW(3), INTERVAL 30 MINUTE), DATE_SUB(NOW(3), INTERVAL 20 MINUTE)),

('task-20261204-0013', 'arm_1',   85.0,  15.0, 318.0, 'calib-v3-20261201', 1, 'bin_kitchen',    8000, 'EXECUTING',
 NULL, 0, 0, NULL, 0, DATE_SUB(NOW(3), INTERVAL 10 MINUTE), DATE_SUB(NOW(3), INTERVAL 5 MINUTE));


-- -----------------------------------------------------------
-- 视觉识别事件（与任务关联 + 独立识别）
-- -----------------------------------------------------------
INSERT INTO detection_event (event_id, task_id, frame_id, class_id, confidence, bbox_px, center_px, inference_ms, captured_at) VALUES
('det-0001', 'task-20261204-0001', 'frm-20261204-0015', 'recyclable', 0.942, '[210,180,120,90]', '[270,225]', 28.3, DATE_SUB(NOW(3), INTERVAL 28 HOUR)),
('det-0002', 'task-20261204-0002', 'frm-20261204-0023', 'kitchen',    0.887, '[320,150,100,80]', '[370,190]', 31.1, DATE_SUB(NOW(3), INTERVAL 26 HOUR)),
('det-0003', 'task-20261204-0003', 'frm-20261204-0031', 'hazardous',  0.915, '[180,220,80,75]',  '[220,257]', 29.7, DATE_SUB(NOW(3), INTERVAL 24 HOUR)),
('det-0004', 'task-20261204-0004', 'frm-20261204-0042', 'other',      0.783, '[250,170,95,85]',  '[297,212]', 33.5, DATE_SUB(NOW(3), INTERVAL 20 HOUR)),
('det-0005', 'task-20261204-0005', 'frm-20261204-0055', 'recyclable', 0.956, '[190,200,110,88]', '[245,244]', 27.8, DATE_SUB(NOW(3), INTERVAL 18 HOUR)),
('det-0006', 'task-20261204-0006', 'frm-20261204-0068', 'kitchen',    0.892, '[300,160,105,82]', '[352,201]', 30.4, DATE_SUB(NOW(3), INTERVAL 15 HOUR)),
('det-0007', 'task-20261204-0007', 'frm-20261204-0079', 'other',      0.821, '[260,190,90,80]',  '[305,230]', 28.9, DATE_SUB(NOW(3), INTERVAL 12 HOUR)),
('det-0008', 'task-20261204-0009', 'frm-20261204-0091', 'recyclable', 0.874, '[200,210,100,85]', '[250,252]', 31.2, DATE_SUB(NOW(3), INTERVAL 8 HOUR)),
('det-0009', 'task-20261204-0010', 'frm-20261204-0103', 'kitchen',    0.903, '[310,170,98,80]',  '[359,210]', 29.5, DATE_SUB(NOW(3), INTERVAL 6 HOUR)),
('det-0010', 'task-20261204-0011', 'frm-20261204-0115', 'hazardous',  0.931, '[175,230,78,72]',  '[214,266]', 30.8, DATE_SUB(NOW(3), INTERVAL 4 HOUR)),
-- 独立识别（未提交任务）
('det-0011', NULL, 'frm-20261204-0130', 'recyclable', 0.765, '[220,185,115,92]', '[277,231]', 27.1, DATE_SUB(NOW(3), INTERVAL 2 HOUR)),
('det-0012', NULL, 'frm-20261204-0145', 'other',      0.802, '[245,195,92,78]',  '[291,234]', 32.6, DATE_SUB(NOW(3), INTERVAL 1 HOUR));


-- -----------------------------------------------------------
-- 机械臂执行记录
-- -----------------------------------------------------------
INSERT INTO arm_execution (execution_id, task_id, status, servo_state, duration_ms, error_code, recorded_at) VALUES
('exec-0001', 'task-20261204-0001', 'SUCCESS', '{"servo_1":1024,"servo_2":2048,"servo_3":1536,"servo_4":3072,"servo_5":4096,"servo_6":2560}', 2340.5, NULL, DATE_SUB(NOW(3), INTERVAL 28 HOUR)),
('exec-0002', 'task-20261204-0002', 'SUCCESS', '{"servo_1":1100,"servo_2":2100,"servo_3":1600,"servo_4":3100,"servo_5":4100,"servo_6":2600}', 1980.2, NULL, DATE_SUB(NOW(3), INTERVAL 26 HOUR)),
('exec-0003', 'task-20261204-0003', 'SUCCESS', '{"servo_1":980,"servo_2":2000,"servo_3":1500,"servo_4":3000,"servo_5":4000,"servo_6":2500}', 2105.7, NULL, DATE_SUB(NOW(3), INTERVAL 24 HOUR)),
('exec-0004', 'task-20261204-0004', 'SUCCESS', '{"servo_1":1050,"servo_2":2080,"servo_3":1560,"servo_4":3050,"servo_5":4050,"servo_6":2580}', 2450.1, NULL, DATE_SUB(NOW(3), INTERVAL 20 HOUR)),
('exec-0005', 'task-20261204-0005', 'SUCCESS', '{"servo_1":1024,"servo_2":2048,"servo_3":1536,"servo_4":3072,"servo_5":4096,"servo_6":2560}', 2015.8, NULL, DATE_SUB(NOW(3), INTERVAL 18 HOUR)),
('exec-0006', 'task-20261204-0006', 'SUCCESS', '{"servo_1":1080,"servo_2":2020,"servo_3":1540,"servo_4":3060,"servo_5":4080,"servo_6":2540}', 1890.3, NULL, DATE_SUB(NOW(3), INTERVAL 15 HOUR)),
('exec-0007', 'task-20261204-0007', 'SUCCESS', '{"servo_1":1040,"servo_2":2060,"servo_3":1550,"servo_4":3080,"servo_5":4070,"servo_6":2550}', 2210.0, NULL, DATE_SUB(NOW(3), INTERVAL 12 HOUR)),
('exec-0008-retry-1', 'task-20261204-0009', 'FAILED', '{"servo_1":1020,"servo_2":2040,"servo_3":1530,"servo_4":3060,"servo_5":4080,"servo_6":2550}', 5000.0, NULL, DATE_SUB(NOW(3), INTERVAL 8 HOUR)),
('exec-0008-retry-2', 'task-20261204-0009', 'FAILED', '{"servo_1":1020,"servo_2":2040,"servo_3":1530,"servo_4":3060,"servo_5":4080,"servo_6":2550}', 8100.0, 'ARM_TIMEOUT', DATE_SUB(NOW(3), INTERVAL 8 HOUR)),
('exec-0009',   'task-20261204-0010', 'FAILED', '{"servo_1":1018,"servo_2":2038,"servo_3":1528,"servo_4":3058,"servo_5":4078,"servo_6":2538}', 3200.5, 'GRAB_FAILED', DATE_SUB(NOW(3), INTERVAL 6 HOUR));


-- -----------------------------------------------------------
-- 异常事件
-- -----------------------------------------------------------
INSERT INTO exception_event (exception_id, task_id, exception_type, module, occurred_at, message, retried, final_result) VALUES
('exc-0001', 'task-20261204-0008', 'OUT_OF_BOUNDS',     'control', DATE_SUB(NOW(3), INTERVAL 10 HOUR), '目标点 (-300, 200) 超出有效工作区 400x300mm', 0, 'PROPAGATED'),
('exc-0002', 'task-20261204-0009', 'ARM_TIMEOUT',       'robot_agent', DATE_SUB(NOW(3), INTERVAL 8 HOUR), '机械臂动作执行超时 8s', 1, 'PROPAGATED'),
('exc-0003', 'task-20261204-0010', 'GRAB_FAILED',       'control', DATE_SUB(NOW(3), INTERVAL 6 HOUR), '夹爪抓取失败，未检测到物体', 0, 'PROPAGATED'),
('exc-0004', 'task-20261204-0011', 'SERVICE_UNAVAILABLE','api', DATE_SUB(NOW(3), INTERVAL 4 HOUR), '急停触发，系统进入 SAFE_MODE', 0, 'SAFE_MODE'),
('exc-0005', NULL,                  'LOW_CONFIDENCE',    'vision', DATE_SUB(NOW(3), INTERVAL 3 HOUR), '识别置信度 0.58 低于阈值 0.70，已丢弃该帧', 0, 'RECOVERED'),
('exc-0006', 'task-20261204-0005', 'LOW_CONFIDENCE',    'vision', DATE_SUB(NOW(3), INTERVAL 18 HOUR), '初次识别置信度 0.65，重试后 0.956 通过', 1, 'RECOVERED');


-- -----------------------------------------------------------
-- 语音命令日志
-- -----------------------------------------------------------
INSERT INTO voice_command (command_id, text, confidence, captured_at, latency_ms, is_command) VALUES
('voice-001', '帮我分类',          0.96, DATE_SUB(NOW(3), INTERVAL 30 HOUR), 420.5, 1),
('voice-002', '归位',              0.88, DATE_SUB(NOW(3), INTERVAL 25 HOUR), 380.2, 1),
('voice-003', '今天天气怎么样啊',  0.92, DATE_SUB(NOW(3), INTERVAL 22 HOUR), 395.0, 0),
('voice-004', '停止',              0.97, DATE_SUB(NOW(3), INTERVAL 20 HOUR), 360.8, 1),
('voice-005', '帮我抓一下那个瓶子',0.85, DATE_SUB(NOW(3), INTERVAL 15 HOUR), 410.3, 1),
('voice-006', '这个东西是什么',    0.90, DATE_SUB(NOW(3), INTERVAL 10 HOUR), 388.6, 0),
('voice-007', '可以开始分拣了',    0.87, DATE_SUB(NOW(3), INTERVAL 5 HOUR),  402.1, 1),
('voice-008', 'hello world',       0.94, DATE_SUB(NOW(3), INTERVAL 1 HOUR),  355.5, 0);


-- -----------------------------------------------------------
-- 手势识别事件
-- -----------------------------------------------------------
INSERT INTO gesture_event (event_id, gesture_type, gesture_code, confidence, captured_at, latency_ms, control_linked) VALUES
('gest-001', 'FIST',        0, 0.95, DATE_SUB(NOW(3), INTERVAL 32 HOUR), 45.2, 1),
('gest-002', 'OPEN',        1, 0.89, DATE_SUB(NOW(3), INTERVAL 30 HOUR), 48.1, 1),
('gest-003', 'POINT',       2, 0.92, DATE_SUB(NOW(3), INTERVAL 28 HOUR), 43.7, 1),
('gest-004', 'THUMBS_UP',   3, 0.78, DATE_SUB(NOW(3), INTERVAL 25 HOUR), 52.0, 0),
('gest-005', 'FIST',        0, 0.97, DATE_SUB(NOW(3), INTERVAL 22 HOUR), 41.5, 1),
('gest-006', 'PEACE',       4, 0.86, DATE_SUB(NOW(3), INTERVAL 18 HOUR), 47.8, 0),
('gest-007', 'OPEN',        1, 0.93, DATE_SUB(NOW(3), INTERVAL 14 HOUR), 44.3, 1),
('gest-008', 'POINT',       2, 0.90, DATE_SUB(NOW(3), INTERVAL 10 HOUR), 46.9, 1),
('gest-009', 'THUMBS_DOWN', 5, 0.82, DATE_SUB(NOW(3), INTERVAL 6 HOUR),  49.2, 0),
('gest-010', 'FIST',        0, 0.98, DATE_SUB(NOW(3), INTERVAL 2 HOUR),  42.1, 1);
