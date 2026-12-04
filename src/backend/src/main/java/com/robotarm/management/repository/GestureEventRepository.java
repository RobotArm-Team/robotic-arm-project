package com.robotarm.management.repository;

import com.robotarm.management.domain.GestureEvent;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

/**
 * 手势识别事件仓库。
 */
public interface GestureEventRepository extends JpaRepository<GestureEvent, String> {

    List<GestureEvent> findAllByOrderByCapturedAtDesc(Pageable pageable);

    long countByGestureType(String gestureType);
}
