package ru.kstolu.meals;

import java.net.URI;
import java.util.Locale;
import java.util.regex.Pattern;

/** Only the local bundle is executable. API calls share its origin and cookie jar. */
final class Server {
    private static final Pattern ASSET = Pattern.compile("/assets/[a-zA-Z0-9_-]+\\.(css|js|woff2?)");
    final String origin;

    Server(String input, boolean debug) {
        URI uri = URI.create(input.trim());
        String host = uri.getHost();
        int port = uri.getPort();
        boolean https = "https".equals(uri.getScheme());
        if (host == null || uri.getRawUserInfo() != null || uri.getRawQuery() != null
                || uri.getRawFragment() != null || !uri.getRawPath().matches("/?")
                || !uri.getRawAuthority().equals(host + (port == -1 ? "" : ":" + port))
                || port == 0 || port > 65535
                || !(https || (debug && "http".equals(uri.getScheme()) && local(host)))) {
            throw new IllegalArgumentException("Invalid server");
        }
        boolean standard = port == -1 || port == (https ? 443 : 80);
        origin = uri.getScheme() + "://" + host.toLowerCase(Locale.ROOT) + (standard ? "" : ":" + port);
    }

    private static boolean local(String host) {
        if (host.equals("localhost") || host.equals("127.0.0.1")) return true;
        String[] parts = host.split("\\.", -1);
        if (parts.length != 4) return false;
        for (String part : parts) {
            if (!part.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(part) > 255) return false;
        }
        int second = Integer.parseInt(parts[1]);
        return parts[0].equals("10") || (parts[0].equals("192") && second == 168)
                || (parts[0].equals("172") && second >= 16 && second <= 31);
    }

    enum Route { INDEX, ASSET, API, BLOCK }

    Route route(String url, boolean document, String method) {
        if (!url.startsWith(origin + "/")) return Route.BLOCK;
        String path = url.substring(origin.length()).split("[?#]", 2)[0];
        if (document) return path.equals("/") && method.equals("GET") ? Route.INDEX : Route.BLOCK;
        if (path.startsWith("/api/")) return Route.API;
        if (method.equals("GET") && ASSET.matcher(path).matches()) return Route.ASSET;
        return Route.BLOCK;
    }
}
