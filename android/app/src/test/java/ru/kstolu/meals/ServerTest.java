package ru.kstolu.meals;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertThrows;
import org.junit.Test;

public class ServerTest {
    private final Server app = new Server("https://Meals.example:443/", false);

    @Test public void stableOrigin() {
        assertEquals("https://meals.example", app.origin);
        assertEquals("https://meals.example:8443", new Server("https://meals.example:8443", true).origin);
    }

    @Test public void httpForLocalDebugOnly() {
        for (String host : new String[] {"localhost", "127.0.0.1", "10.0.2.2", "172.16.0.1", "172.31.1.1", "192.168.1.5"}) {
            String address = "http://" + host + ":8080";
            assertEquals(address, new Server(address, true).origin);
            assertThrows(IllegalArgumentException.class, () -> new Server(address, false));
        }
    }

    @Test public void rejectInvalidServers() {
        for (String address : new String[] {"http://example.org", "http://172.32.0.1", "http://172.15.0.1",
                "http://10.256.0.1", "http://10.0.0.019", "http://localhost.evil", "https://meals.example/path",
                "https://meals.example:0", "https://meals.example:65536", "https://meals.example:080",
                "https://meals.example?query", "https://meals.example#hash", "https://a@b", "file:///data", "bad"}) {
            assertThrows(address, IllegalArgumentException.class, () -> new Server(address, true));
        }
    }

    @Test public void onlyApiCanReachNetwork() {
        assertEquals(Server.Route.INDEX, app.route(app.origin + "/#/recipes", true, "GET"));
        assertEquals(Server.Route.ASSET, app.route(app.origin + "/assets/index-xyz_01.js", false, "GET"));
        assertEquals(Server.Route.API, app.route(app.origin + "/api/auth/login", false, "POST"));
        assertEquals(Server.Route.API, app.route(app.origin + "/api/me?q=1", false, "GET"));
        assertEquals(Server.Route.BLOCK, app.route(app.origin + "/api/me", true, "GET"));
        assertEquals(Server.Route.BLOCK, app.route(app.origin + "/", true, "POST"));
        for (String url : new String[] {app.origin + ".evil/api/me", app.origin + "@evil/api/me",
                app.origin + "/assets/../file.js", app.origin + "/assets/%2e%2e/key", app.origin + "/bundle.js",
                "http://meals.example/api/me", "file:///etc/hosts"}) {
            assertEquals(Server.Route.BLOCK, app.route(url, false, "GET"));
        }
    }
}
