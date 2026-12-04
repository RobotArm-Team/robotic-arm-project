package com.robotarm.management.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

import java.time.Instant;

/**
 * 语音识别命令日志，对应表 voice_command。
 *
 * <p>记录由板子上的离线语音识别模块产生的全部文本，
 * 便于后续看板回放和命令词命中率统计。
 */
@Entity
@Table(name = "voice_command")
public class VoiceCommand {

    @Id
    @Column(name = "command_id", nullable = false, length = 64)
    private String commandId;

    @Column(name = "text", nullable = false, length = 256)
    private String text;

    @Column(name = "confidence", nullable = false)
    private double confidence;

    @Column(name = "captured_at", nullable = false)
    private Instant capturedAt;

    @Column(name = "latency_ms", nullable = false)
    private double latencyMs;

    @Column(name = "is_command", nullable = false)
    private boolean command;

    protected VoiceCommand() {
    }

    public VoiceCommand(String commandId, String text, double confidence, Instant capturedAt,
                        double latencyMs, boolean command) {
        this.commandId = commandId;
        this.text = text;
        this.confidence = confidence;
        this.capturedAt = capturedAt;
        this.latencyMs = latencyMs;
        this.command = command;
    }

    public String getCommandId() { return commandId; }
    public String getText() { return text; }
    public double getConfidence() { return confidence; }
    public Instant getCapturedAt() { return capturedAt; }
    public double getLatencyMs() { return latencyMs; }
    public boolean isCommand() { return command; }
}
