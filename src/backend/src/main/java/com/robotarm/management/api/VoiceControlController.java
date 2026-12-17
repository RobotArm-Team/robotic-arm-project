package com.robotarm.management.api;

import com.robotarm.management.service.RobotAgentClient;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 语音指令 → 机械臂动作联动代理（对应板子 voice_to_action.ipynb 的绑定规则）。
 *
 * <p>识别仍在板子 5020 完成，绑定与动作分发在 robot_agent 内执行，
 * 前端只负责开关与展示最近一次命中的指令。
 */
@RestController
@RequestMapping("/api/v1/voice")
public class VoiceControlController {

    private final RobotAgentClient robotAgentClient;

    public VoiceControlController(RobotAgentClient robotAgentClient) {
        this.robotAgentClient = robotAgentClient;
    }

    @GetMapping("/control/status")
    public Map<String, Object> status() {
        return robotAgentClient.voiceControlStatus();
    }

    @PostMapping("/control/start")
    public ResponseEntity<Map<String, Object>> start() {
        return ResponseEntity.status(HttpStatus.ACCEPTED).body(robotAgentClient.voiceControlStart());
    }

    @PostMapping("/control/stop")
    public ResponseEntity<Map<String, Object>> stop() {
        return ResponseEntity.status(HttpStatus.ACCEPTED).body(robotAgentClient.voiceControlStop());
    }
}
