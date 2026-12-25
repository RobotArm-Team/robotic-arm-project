package com.robotarm.management.service;

import org.springframework.context.annotation.Profile;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;
import org.springframework.transaction.annotation.Transactional;
import java.time.LocalDate;
import java.util.*;

@RestController
@Profile("live")
@RequestMapping("/api/v1")
@Transactional(readOnly=true)
public class LiveDashboard {
    private final JdbcTemplate db;
    LiveDashboard(JdbcTemplate db) { this.db = db; }

    @GetMapping("/exceptions")
    public List<Map<String,Object>> errors(@RequestParam(defaultValue="") String task,
            @RequestParam(defaultValue="") String type, @RequestParam(required=false) LocalDate day) {
        return db.queryForList("""
            SELECT e.*, t.status, UNIX_TIMESTAMP(e.occurred_at)*1000 AS stamp
            FROM exception_event e LEFT JOIN sort_task t ON e.task_id=t.task_id
            WHERE (?='' OR LOCATE(?,e.task_id)>0 OR LOCATE(?,exception_type)>0)
            AND (?='' OR exception_type=?) AND (? IS NULL OR DATE(occurred_at+INTERVAL 8 HOUR)=?)
            ORDER BY occurred_at DESC LIMIT 500
            """,task,task,task,type,type,day,day);
    }

    @GetMapping("/dashboard")
    public Map<String,Object> dashboard(@RequestParam(defaultValue="") String task,
            @RequestParam(defaultValue="") String status) {
        return Map.of(
            "device",db.queryForList("SELECT *,TIMESTAMPDIFF(SECOND,last_seen,UTC_TIMESTAMP()) AS age_s FROM device_sync"),
            "bins",db.queryForList("SELECT bin_id,class_id,bin_label,fill_level FROM bin_config ORDER BY bin_id"),
            "counts",db.queryForMap("SELECT COUNT(*) attempts,COUNT(IF(status='REMOVED',1,NULL)) removed,COUNT(IF(status='EMPTY',1,NULL)) empty_grips FROM arm_execution"),
            "daily",db.queryForList("""
                SELECT DATE_FORMAT(created_at+INTERVAL 8 HOUR,'%Y-%m-%d') AS day,COUNT(*) AS total,
                SUM(status='SUCCEEDED') AS done,SUM(status IN ('FAILED','SAFE_MODE')) AS failed,
                ROUND(AVG(duration_ms)) AS avg_ms FROM sort_task GROUP BY 1 ORDER BY 1 DESC
                """),
            "classes",db.queryForList("""
                SELECT DATE_FORMAT(d.captured_at+INTERVAL 8 HOUR,'%Y-%m-%d') AS day,d.class_id,
                COUNT(*) AS samples,COUNT(a.execution_id) AS attempts,COUNT(IF(a.status='REMOVED',1,NULL)) AS removed,
                COUNT(IF(a.status='EMPTY',1,NULL)) AS empty_grips
                FROM detection_event d LEFT JOIN arm_execution a ON d.event_id=a.execution_id GROUP BY 1,2 ORDER BY 1 DESC
                """),
            "events",db.queryForList("""
                SELECT t.task_id,t.arm_id,t.source_label,t.status,t.error_code,t.retry_count,t.duration_ms,
                UNIX_TIMESTAMP(t.created_at)*1000 AS stamp,COALESCE(a.x_mm,t.x_mm) x_mm,COALESCE(a.y_mm,t.y_mm) y_mm,
                a.status AS result,d.class_id,d.confidence,a.execution_id
                FROM sort_task t LEFT JOIN arm_execution a ON a.task_id=t.task_id
                LEFT JOIN detection_event d ON d.event_id=a.execution_id
                WHERE (?='' OR LOCATE(?,t.task_id)>0) AND (?='' OR t.status=?)
                ORDER BY t.created_at DESC,a.recorded_at DESC LIMIT 100
                """,task,task,status,status),
            "latest",db.queryForList("""
                SELECT class_id,confidence,center_px,UNIX_TIMESTAMP(captured_at)*1000 AS stamp
                FROM detection_event ORDER BY captured_at DESC LIMIT 5
                """));
    }
}
