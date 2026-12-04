package com.robotarm.management.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

import java.time.Instant;

/**
 * 手势识别事件日志，对应表 gesture_event。
 *
 * <p>记录由板子摄像头手势识别模块产生的事件，
 * 便于看板回放以及联动机械臂动作的审计。
 */
@Entity
@Table(name = "gesture_event")
public class GestureEvent {

    @Id
    @Column(name = "event_id", nullable = false, length = 64)
    private String eventId;

    @Column(name = "gesture_type", nullable = false, length = 32)
    private String gestureType;

    @Column(name = "gesture_code", nullable = false)
    private int gestureCode;

    @Column(name = "confidence", nullable = false)
    private double confidence;

    @Column(name = "captured_at", nullable = false)
    private Instant capturedAt;

    @Column(name = "latency_ms", nullable = false)
    private double latencyMs;

    @Column(name = "control_linked", nullable = false)
    private boolean controlLinked;

    protected GestureEvent() {
    }

    public GestureEvent(String eventId, String gestureType, int gestureCode, double confidence,
                        Instant capturedAt, double latencyMs, boolean controlLinked) {
        this.eventId = eventId;
        this.gestureType = gestureType;
        this.gestureCode = gestureCode;
        this.confidence = confidence;
        this.capturedAt = capturedAt;
        this.latencyMs = latencyMs;
        this.controlLinked = controlLinked;
    }

    public String getEventId() { return eventId; }
    public String getGestureType() { return gestureType; }
    public int getGestureCode() { return gestureCode; }
    public double getConfidence() { return confidence; }
    public Instant getCapturedAt() { return capturedAt; }
    public double getLatencyMs() { return latencyMs; }
    public boolean isControlLinked() { return controlLinked; }
}
