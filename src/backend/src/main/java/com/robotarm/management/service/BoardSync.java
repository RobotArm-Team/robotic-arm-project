package com.robotarm.management.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.context.annotation.Profile;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import java.sql.Timestamp;
import java.util.UUID;

@Component
@Profile("live")
@EnableScheduling
public class BoardSync {
    private final JdbcTemplate db;
    private final TransactionTemplate tx;
    private final RobotAgentClient agent;
    private final ObjectMapper mapper = new ObjectMapper();
    private String outage;
    private long sample = -1;
    private long heartbeat;

    BoardSync(JdbcTemplate db, TransactionTemplate tx, RobotAgentClient agent) {
        this.db = db;
        this.tx = tx;
        this.agent = agent;
    }

    @Scheduled(fixedDelay = 350)
    public void poll() {
        long cursor = db.queryForObject("SELECT COALESCE(MAX(log_offset),0) FROM device_sync", Long.class);
        JsonNode data;
        try {
            data = mapper.valueToTree(agent.sortFeed(cursor));
            if (!data.path("runs").isArray() || !data.path("offset").isNumber())
                throw new IllegalStateException();
        } catch (RuntimeException e) {
            if (outage == null) {
                String id = UUID.randomUUID().toString();
                db.update("INSERT INTO exception_event(exception_id,exception_type,module,message,final_result) VALUES (?,'SERVICE_UNAVAILABLE','robot_agent','板端分拣数据接口不可用','OFFLINE')", id);
                outage = id;
            }
            return;
        }
        long now = System.currentTimeMillis();
        long bucket = data.path("sample").asLong(-1);
        if (cursor == data.get("offset").asLong() && sample == bucket && outage == null && now-heartbeat < 1500) return;
        tx.executeWithoutResult(txStatus -> {
            for (JsonNode run : data.path("runs")) saveRun(run);
            if (bucket >= 0 && bucket != sample) {
                int i = 0;
                for (JsonNode item : data.path("preview"))
                    detection("view-"+bucket+"-"+i++, null, item, new Timestamp(now));
            }
            db.update("""
                INSERT INTO device_sync(arm_id,log_offset,last_seen,busy,dry_run,camera,recognition)
                VALUES ('arm_1',?,UTC_TIMESTAMP(3),?,?,?,?)
                ON DUPLICATE KEY UPDATE log_offset=VALUES(log_offset),last_seen=VALUES(last_seen),
                busy=VALUES(busy),dry_run=VALUES(dry_run),camera=VALUES(camera),recognition=VALUES(recognition)
                """,data.get("offset").asLong(), data.path("busy").asBoolean(), data.path("dry").asBoolean(),
                data.path("camera").asText(), data.path("recognition").asBoolean());
            db.update("UPDATE exception_event SET final_result='RECOVERED',retried=1 WHERE module='robot_agent' AND final_result='OFFLINE'");
        });
        heartbeat = now;
        sample = bucket;
        outage = null;
    }

    private void detection(String id, String task, JsonNode item, Timestamp at) {
        if (!item.hasNonNull("class_id")) return;
        db.update("""
            INSERT INTO detection_event(event_id,task_id,frame_id,class_id,confidence,bbox_px,center_px,inference_ms,captured_at)
            VALUES (?,?,?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE event_id=event_id
            """,id,task,item.path("frame_id").asText(null),item.get("class_id").asText(),
            item.path("confidence").numberValue(),item.hasNonNull("bbox_px")?item.get("bbox_px").toString():null,
            item.hasNonNull("center_px")?item.get("center_px").toString():null,item.path("inference_ms").numberValue(),at);
    }

    void saveRun(JsonNode r) {
        String id = r.get("id").asText();
        long start = r.get("start").asLong()*1000;
        long end = r.path("end").asLong()*1000;
        JsonNode picks = r.path("picks");
        JsonNode first = picks.path(0);
        String code = r.path("code").asText(null);
        int retries = r.get("retries").asInt();
        boolean verified = false;
        for (JsonNode p : picks) verified |= "REMOVED".equals(p.path("result").asText());
        db.update("""
            INSERT INTO sort_task(task_id,source_label,x_mm,y_mm,status,created_at,updated_at,duration_ms,retry_count,error_code,vision_verified)
            VALUES (?,?,?,?,?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE
            x_mm=VALUES(x_mm),y_mm=VALUES(y_mm),status=VALUES(status),updated_at=VALUES(updated_at),
            duration_ms=VALUES(duration_ms),retry_count=VALUES(retry_count),error_code=VALUES(error_code),vision_verified=VALUES(vision_verified)
            """,id,r.get("label").asText(),first.path("x").numberValue(),first.path("y").numberValue(),
            r.get("status").asText(),new Timestamp(start),new Timestamp(end>0?end:start),
            end>=start?end-start:null,retries,code,verified);
        int index = 0;
        for (JsonNode p : picks) {
            Timestamp at = new Timestamp(p.get("at").asLong()*1000);
            String key = id+"-"+(++index);
            db.update("""
                INSERT INTO arm_execution(execution_id,task_id,status,x_mm,y_mm,target_pose,recorded_at)
                VALUES (?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE status=VALUES(status)
                """,key,id,p.get("result").asText(),p.get("x").asDouble(),p.get("y").asDouble(),p.get("pose").asText(),at);
            detection(key,id,p.path("target"),at);
        }
        if (code != null) db.update("""
            INSERT INTO exception_event(exception_id,task_id,exception_type,module,occurred_at,message,retried,final_result)
            VALUES (?,?,?,'control',?,?,?,'FAILED') ON DUPLICATE KEY UPDATE message=VALUES(message)
            """,id,id,code,new Timestamp(end>0?end:start),r.get("error").asText(),retries>0);
    }
}
