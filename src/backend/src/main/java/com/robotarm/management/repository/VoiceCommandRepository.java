package com.robotarm.management.repository;

import com.robotarm.management.domain.VoiceCommand;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

/**
 * 语音识别命令日志仓库。
 */
public interface VoiceCommandRepository extends JpaRepository<VoiceCommand, String> {

    List<VoiceCommand> findAllByOrderByCapturedAtDesc(Pageable pageable);

    long countByCommand(boolean command);
}
