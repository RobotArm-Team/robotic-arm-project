package com.robotarm.management;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;

@SpringBootTest(properties = {"spring.profiles.active=test","spring.datasource.url=jdbc:h2:mem:armtest"})
class ManagementApplicationTests {

	@Test
	void contextLoads() {
	}

}
