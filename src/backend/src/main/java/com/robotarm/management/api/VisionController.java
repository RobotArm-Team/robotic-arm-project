package com.robotarm.management.api;

import com.robotarm.management.service.RobotAgentClient;
import java.time.Instant;
import jakarta.annotation.PreDestroy;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.file.Files;
import java.nio.file.Path;
import java.io.IOException;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 垃圾分拣：摄像头画面、YOLO 识别结果汇聚、按类别抓取投放。
 *
 * <p>优先使用板端白区识别。旧版代理仍通过本地 YOLO 和 {@code POST /detections} 回传。
 */
@RestController
@RequestMapping("/api/v1/vision")
public class VisionController {

    private static final Set<String> CLASSES =
            Set.of("recyclable", "hazardous", "kitchen", "other");
    private static final Map<String, String> CLASS_LABELS = Map.of(
            "recyclable", "可回收物",
            "hazardous", "有害垃圾",
            "kitchen", "厨余垃圾",
            "other", "其他垃圾");
    /** 识别结果超过该时长未更新视为过期。 */
    private static final long STALE_MS = 3000;

    private final RobotAgentClient client;
    private final AtomicReference<Map<String, Object>> latest = new AtomicReference<>();
    private final AtomicReference<Long> latestAt = new AtomicReference<>(0L);

    public VisionController(RobotAgentClient client) {
        this.client = client;
    }

    private Process detector;
    private String detectorSession;
    private long startedAt;
    private String launchError;

    private synchronized String detectorStatus(boolean running, int port) {
        if (!running) {
            stopDetector();
            return "已停止";
        }
        long now = System.currentTimeMillis();
        if (detector == null || !detector.isAlive()) {
            if (now - startedAt < 15000) {
                return launchError != null ? launchError : "识别进程退出，请检查后端日志";
            }
            startedAt = now;
            launchError = null;
            Path root = Path.of("").toAbsolutePath();
            while (root != null && !Files.isRegularFile(root.resolve("src/vision/realtime_detector.py"))) {
                root = root.getParent();
            }
            if (root == null) {
                return launchError = "找不到识别脚本，请从项目目录启动后端";
            }
            String base = "http://127.0.0.1:" + port + "/api/v1/vision/";
            try {
                ProcessBuilder builder = new ProcessBuilder(System.getenv().getOrDefault("VISION_PYTHON", "python"),
                        "-u", "src/vision/realtime_detector.py", "--frame-url", base + "frame",
                        "--callback-url", base + "detections", "--min-confidence", "0.35",
                        "--confirm-frames", "3", "--confirm-min", "2", "--roi", "0", "0", "1", "1")
                        .directory(root.toFile()).inheritIO();
                detectorSession = java.util.UUID.randomUUID().toString();
                builder.environment().put("VISION_SESSION", detectorSession);
                detector = builder.start();
            } catch (IOException e) {
                return launchError = "无法启动 Python，请检查 VISION_PYTHON";
            }
        }
        if (latestAt.get() >= startedAt && now - latestAt.get() <= STALE_MS) return "识别中";
        return now - startedAt < 15000 ? "加载中，等待首帧" : "未收到结果，请检查画面和后端日志";
    }

    @PreDestroy
    private synchronized void stopDetector() {
        if (detector != null) {
            detector.destroy();
            detector = null;
            latest.set(null);
        }
        startedAt = 0;
    }

    /** 识别侧回传一帧确认结果。 */
    @PostMapping("/detections")
    public synchronized ResponseEntity<Map<String, Object>> detections(@RequestBody Map<String, Object> body) {
        // Ignore late frames from previous runs and concurrent standalone detectors.
        if (detector != null && detector.isAlive()
                ? !detectorSession.equals(body.get("session"))
                : body.containsKey("session")) {
            return ResponseEntity.accepted().body(Map.of("status", "IGNORED"));
        }
        body.remove("session");
        if (!body.containsKey("class_id") && List.of().equals(body.get("detections"))) {
            latest.set(null);
            latestAt.set(System.currentTimeMillis());
            return ResponseEntity.accepted().body(Map.of("status", "CLEARED"));
        }
        Object classId = body.get("class_id");
        if (classId == null || !CLASSES.contains(String.valueOf(classId))) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "VALIDATION_ERROR",
                    "class_id 必须是 " + CLASSES, null);
        }
        latest.set(body);
        latestAt.set(System.currentTimeMillis());
        return ResponseEntity.status(HttpStatus.ACCEPTED)
                .body(Map.of("status", "ACCEPTED", "class_id", classId));
    }

    /** 最近一次识别结果；超过 3 秒未更新则认为目标已离开。 */
    @GetMapping("/latest")
    public Map<String, Object> latest() {
        Map<String, Object> detection = latest.get();
        long age = System.currentTimeMillis() - latestAt.get();
        boolean fresh = detection != null && age <= STALE_MS;
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("detection", fresh ? detection : null);
        result.put("stale", detection != null && !fresh);
        result.put("age_ms", detection == null ? null : age);
        return result;
    }

    @GetMapping("/status")
    public Map<String, Object> status(HttpServletRequest request) {
        Map<String, Object> result = new LinkedHashMap<>();
        Map<String, Object> camera = client.visionStatus();
        result.put("camera", camera);
        boolean running = Boolean.TRUE.equals(camera.get("running"));
        if (camera.get("white") instanceof Map<?, ?> white) {
            stopDetector();
            boolean fresh = running && Boolean.TRUE.equals(white.get("fresh"));
            if (fresh && white.get("stack") instanceof Map<?, ?> stack) {
                result.put("stack", stack);
            }
            Map<String, Object> frame = new LinkedHashMap<>();
            frame.put("age_ms", white.get("age_ms"));
            frame.put("stale", !fresh);
            frame.put("detection", fresh && white.containsKey("class_id") ? white : null);
            result.put("detector", !running ? "已停止" : fresh ? "板端识别" : "等待新帧");
            result.put("latest", frame);
        } else {
            result.put("detector", detectorStatus(running, request.getLocalPort()));
            result.put("latest", latest());
        }
        result.put("classes", classes());
        return result;
    }

    @GetMapping("/classes")
    public List<Map<String, Object>> classes() {
        return CLASSES.stream().sorted().map(id -> {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("class_id", id);
            item.put("label", CLASS_LABELS.get(id));
            return item;
        }).toList();
    }

    @PostMapping("/camera/start")
    public ResponseEntity<Map<String, Object>> cameraStart() {
        return ResponseEntity.status(HttpStatus.ACCEPTED).body(client.visionStart());
    }

    @PostMapping("/camera/stop")
    public ResponseEntity<Map<String, Object>> cameraStop() {
        Map<String, Object> stopped = client.visionStop();
        stopDetector();
        return ResponseEntity.status(HttpStatus.ACCEPTED).body(stopped);
    }

    /** 摄像头最新一帧；暂无画面返回 204。 */
    @GetMapping("/frame")
    public ResponseEntity<byte[]> frame() {
        byte[] data = client.visionFrame();
        if (data == null) {
            return ResponseEntity.noContent().build();
        }
        return ResponseEntity.ok()
                .header(HttpHeaders.CACHE_CONTROL, "no-store")
                .contentType(MediaType.IMAGE_JPEG)
                .body(data);
    }

    /** 按识别类别执行一次抓取投放。 */
    @PostMapping("/sort")
    public ResponseEntity<Map<String, Object>> sort(@RequestBody Map<String, Object> body) {
        Object raw = body.get("class_id");
        if (raw == null || !CLASSES.contains(String.valueOf(raw))) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "VALIDATION_ERROR",
                    "class_id 必须是 " + CLASSES, null);
        }
        String classId = String.valueOf(raw);
        Map<String, Object> result = new LinkedHashMap<>(client.sort(classId));
        result.put("class_label", CLASS_LABELS.get(classId));
        result.put("requested_at", Instant.now().toString());
        return ResponseEntity.status(HttpStatus.ACCEPTED).body(result);
    }
}
