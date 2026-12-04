package com.robotarm.management.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

import java.time.Instant;

/**
 * 垃圾箱/料筐配置，对应表 bin_config。
 *
 * <p>支撑前端"垃圾分拣"视图展示的类别→料筐映射与填充率。
 */
@Entity
@Table(name = "bin_config")
public class BinConfig {

    @Id
    @Column(name = "bin_id", nullable = false, length = 64)
    private String binId;

    @Column(name = "class_id", nullable = false, length = 32, unique = true)
    private String classId;

    @Column(name = "bin_label", nullable = false, length = 64)
    private String binLabel;

    @Column(name = "fill_level", nullable = false)
    private int fillLevel;

    @Column(name = "max_capacity", nullable = false)
    private int maxCapacity;

    @Column(name = "updated_at", nullable = false)
    private Instant updatedAt;

    protected BinConfig() {
    }

    public BinConfig(String binId, String classId, String binLabel, int fillLevel, int maxCapacity,
                     Instant updatedAt) {
        this.binId = binId;
        this.classId = classId;
        this.binLabel = binLabel;
        this.fillLevel = fillLevel;
        this.maxCapacity = maxCapacity;
        this.updatedAt = updatedAt;
    }

    public String getBinId() { return binId; }
    public String getClassId() { return classId; }
    public String getBinLabel() { return binLabel; }
    public int getFillLevel() { return fillLevel; }
    public int getMaxCapacity() { return maxCapacity; }
    public Instant getUpdatedAt() { return updatedAt; }
}
