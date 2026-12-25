package com.robotarm.management;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import static org.junit.jupiter.api.Assertions.*;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {"spring.profiles.active=test","spring.datasource.url=jdbc:h2:mem:voicecheck"})
@EnabledIfEnvironmentVariable(named = "CHECK_BOARD_VOICE", matches = "true")
class VoiceStatusTests {
    @Test
    void readsLiveBoardMappingWithoutEnablingMotion(@Value("${local.server.port}") int port) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port
                + "/api/v1/voice/control/status")).GET().build();
        var response = HttpClient.newHttpClient().send(request, HttpResponse.BodyHandlers.ofString());
        assertEquals(200, response.statusCode(), response.body());
        assertTrue(response.body().contains("\"bye\""));
        assertTrue(response.body().contains("\"dance\""));
    }
}
