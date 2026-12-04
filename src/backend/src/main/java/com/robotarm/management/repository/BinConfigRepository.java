package com.robotarm.management.repository;

import com.robotarm.management.domain.BinConfig;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

/**
 * 垃圾箱/料筐配置仓库。
 */
public interface BinConfigRepository extends JpaRepository<BinConfig, String> {

    Optional<BinConfig> findByClassId(String classId);
}
