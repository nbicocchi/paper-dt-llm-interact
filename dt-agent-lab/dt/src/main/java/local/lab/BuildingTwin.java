package local.lab;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.*;
import it.wldt.adapter.digital.DigitalAdapter;
import it.wldt.adapter.digital.event.DigitalActionWldtEvent;
import it.wldt.adapter.physical.*;
import it.wldt.adapter.physical.event.*;
import it.wldt.augmentation.error.AugmentationFunctionError;
import it.wldt.augmentation.function.AugmentationFunction;
import it.wldt.augmentation.result.AugmentationFunctionResultList;
import it.wldt.core.engine.*;
import it.wldt.core.model.DigitalTwinModel;
import it.wldt.core.state.*;
import java.net.*;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.*;

import static java.net.HttpURLConnection.HTTP_ACCEPTED;
import static java.net.HttpURLConnection.HTTP_BAD_REQUEST;
import static java.net.HttpURLConnection.HTTP_FORBIDDEN;
import static java.net.HttpURLConnection.HTTP_INTERNAL_ERROR;
import static java.net.HttpURLConnection.HTTP_NOT_FOUND;
import static java.net.HttpURLConnection.HTTP_OK;
import static java.net.HttpURLConnection.HTTP_UNAVAILABLE;

/** One WLDT twin of the BOPTEST zone and heat pump; clock controlled by runner. */
public final class BuildingTwin {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Map<String, String> SOURCES = Map.of(
        "zoneTemperature", "reaTZon_y", "outsideTemperature", "weaSta_reaWeaTDryBul_y",
        "co2", "reaCO2RooAir_y", "heatPumpPower", "reaPHeaPum_y",
        "cop", "reaCOP_y", "supplyTemperature", "reaTSup_y", "returnTemperature", "reaTRet_y");
    private static final Set<String> TEMPERATURES = Set.of("zoneTemperature", "outsideTemperature", "supplyTemperature", "returnTemperature");
    private static final String TOKEN = required("LAB_ADMIN_TOKEN");
    private static final double KELVIN_OFFSET = 273.15;
    private static final int MIN_SETPOINT = 5;
    private static final int MAX_SETPOINT = 35;
    private static final long DAY_SECONDS = TimeUnit.DAYS.toSeconds(1);
    private static final String SETPOINT_ACTION = "setTemperatureSetpoint";
    private static final String SETPOINT_INPUT = "oveTSet_u";
    private static final String PENDING = "pending";

    private static String required(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException("Missing " + name);
        }
        return value;
    }

    private static Map<String, Object> map(Object value) {
        return JSON.convertValue(value, new TypeReference<Map<String, Object>>() {});
    }

    private static double number(Object value) { return ((Number) value).doubleValue(); }

    private static void checkSetpoint(double celsius) {
        if (!Double.isFinite(celsius) || celsius < MIN_SETPOINT || celsius > MAX_SETPOINT) {
            throw new IllegalArgumentException("Setpoint must be " + MIN_SETPOINT + ".." + MAX_SETPOINT + " Cel");
        }
    }

    private static String unit(String key) {
        if (TEMPERATURES.contains(key) || key.equals("setpoint")) {
            return "Cel";
        }
        return switch (key) { case "co2" -> "ppm"; case "heatPumpPower" -> "W"; case "simulationTime" -> "s"; default -> "1"; };
    }

    public static void main(String[] args) throws Exception {
        int port = args.length == 0 ? 8082 : Integer.parseInt(args[0]);
        BoptestPhysical physical = new BoptestPhysical(required("BOPTEST_TEST_ID"),
            System.getenv().getOrDefault("BOPTEST_URL", "http://127.0.0.1:8000"));
        BuildingModel model = new BuildingModel(physical);
        TwinHttp digital = new TwinHttp(port, model);
        DigitalTwin twin = new DigitalTwin("building-1", model);
        twin.addPhysicalAdapter(physical);
        twin.addDigitalAdapter(digital);
        DigitalTwinEngine engine = new DigitalTwinEngine();
        engine.addDigitalTwin(twin);
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            digital.stopServer();
            try { engine.stopAll(); } catch (Exception e) { e.printStackTrace(); }
        }));
        engine.startAll();
        new CountDownLatch(1).await();
    }

    /**
     * Physical boundary: converts BOPTEST observations to Celsius, accepts queued
     * setpoints, and advances the FMU only when instructed by the runner.
     */
    private static final class BoptestPhysical extends PhysicalAdapter {
        private final String testId, base;
        // BOPTEST's Node proxy expects HTTP/1.1 (no h2c upgrade on POST/PUT).
        private final HttpClient client = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(10)).build();
        private final List<Map<String, Object>> actions = new ArrayList<>();
        private Double pendingSetpoint;
        private volatile double time;

        private BoptestPhysical(String testId, String base) {
            super("boptest-physical");
            this.testId = testId; this.base = base;
        }
        private Object request(String method, String resource, Map<String, ?> body) throws Exception {
            HttpRequest.Builder builder = HttpRequest.newBuilder(URI.create(base + "/" + resource + "/" + testId))
                .timeout(Duration.ofSeconds(120)).header("Content-Type", "application/json");
            builder.method(method, method.equals("GET") ? HttpRequest.BodyPublishers.noBody()
                : HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(body)));
            HttpResponse<String> response = client.send(builder.build(), HttpResponse.BodyHandlers.ofString());
            if (response.statusCode() != HTTP_OK) {
                throw new IllegalStateException("BOPTEST " + response.statusCode() + ": " + response.body());
            }
            Map<String, Object> parsed = map(JSON.readValue(response.body(), Object.class));
            if (number(parsed.get("status")) != HTTP_OK) {
                throw new IllegalStateException(response.body());
            }
            return parsed.get("payload");
        }

        private Map<String, Object> transform(Map<String, Object> raw) {
            Map<String, Object> values = new LinkedHashMap<>();
            SOURCES.forEach((key, source) -> {
                double value = number(raw.get(source));
                values.put(key, TEMPERATURES.contains(key) ? value - KELVIN_OFFSET : value);
            });
            values.put("setpoint", number(raw.get(SETPOINT_INPUT)) - KELVIN_OFFSET);
            values.put("simulationTime", number(raw.get("time")));
            return values;
        }
        @Override public void onAdapterStart() {
            try {
                // Runner has initialized and advanced to the scenario snapshot.
                Map<String, Object> history = map(request("PUT", "results", Map.of(
                    "point_names", points(), "start_time", 0, "final_time", 31536000)));
                List<?> times = (List<?>) history.get("time");
                if (times.isEmpty()) {
                    throw new IllegalStateException("Empty scenario");
                }
                Map<String, Object> raw = new HashMap<>();
                for (String key : history.keySet()) {
                    List<?> series = (List<?>) history.get(key);
                    raw.put(key, series.get(series.size() - 1));
                }
                time = number(raw.get("time"));
                PhysicalAssetDescription pad = new PhysicalAssetDescription();
                transform(raw).forEach((key, value) -> pad.getProperties().add(new PhysicalAssetProperty<>(key, value)));
                pad.getActions().add(new PhysicalAssetAction(SETPOINT_ACTION, "temperature.setpoint", "application/json"));
                notifyPhysicalAdapterBound(pad);
            } catch (Exception e) {
                e.printStackTrace();
                throw new IllegalStateException("BOPTEST binding failed: " + e.getMessage(), e);
            }
        }
        private List<String> points() {
            List<String> points = new ArrayList<>(SOURCES.values());
            points.add(SETPOINT_INPUT);
            return points;
        }
        private synchronized void queue(double celsius) {
            checkSetpoint(celsius);
            for (Map<String, Object> previous : actions) {
                if (previous.get("status").equals(PENDING)) {
                    previous.put("status", "superseded");
                }
            }

            pendingSetpoint = celsius;
            Map<String, Object> action = new LinkedHashMap<>(Map.of(
                "action", SETPOINT_ACTION, "value", celsius,
                "simulationTime", time, "status", PENDING, "index", actions.size() + 1));
            actions.add(action);
        }
        @Override public synchronized void onIncomingPhysicalAction(PhysicalAssetActionWldtEvent<?> event) {
            if (!event.getActionKey().equals(SETPOINT_ACTION)) {
                throw new IllegalArgumentException("Unknown action");
            }
            queue(number(map(event.getBody()).get("value")));
        }
        /** Last queued setpoint wins; all requests remain in the audit log. */
        private synchronized Object advanceTime() throws Exception {
            Map<String, Object> inputs = new HashMap<>();
            if (pendingSetpoint != null) {
                inputs.put(SETPOINT_INPUT, pendingSetpoint + KELVIN_OFFSET);
                inputs.put("oveTSet_activate", 1);
            }
            Map<String, Object> raw = map(request("POST", "advance", inputs));
            for (Map<String, Object> action : actions) {
                if (action.get("status").equals(PENDING)) {
                    action.put("status", "applied");
                }
            }
            pendingSetpoint = null;
            Object nextTime = raw.get("time");
            time = number(nextTime);
            for (Map.Entry<String, Object> value : transform(raw).entrySet()) {
                publishPhysicalAssetPropertyWldtEvent(new PhysicalAssetPropertyWldtEvent<>(value.getKey(), value.getValue()));
            }
            return nextTime;
        }
        private synchronized List<Map<String, Object>> actionLog() {
            return actions.stream().map(LinkedHashMap::new).map(m -> (Map<String, Object>) m).toList();
        }
        private synchronized Map<String, Object> history(String key, double start, double end) throws Exception {
            String source = SOURCES.get(key);
            if (source == null && key.equals("setpoint")) {
                source = SETPOINT_INPUT;
            }
            if (source == null) {
                throw new IllegalArgumentException("Unknown history property");
            }
            if (!Double.isFinite(start) || !Double.isFinite(end) || start > end || end > time || end - start > DAY_SECONDS) {
                throw new IllegalArgumentException("History window must be <= 1 day and not in the future");
            }
            Map<String, Object> raw = map(request("PUT", "results", Map.of(
                "point_names", List.of(source), "start_time", start, "final_time", end)));
            List<?> original = (List<?>) raw.get(source);
            double offset = TEMPERATURES.contains(key) || key.equals("setpoint") ? KELVIN_OFFSET : 0;
            List<Double> values = original.stream().map(v -> number(v) - offset).toList();
            return Map.of("property", key, "unit", unit(key), "time", raw.get("time"), "values", values);
        }
        @Override public void onAdapterStop() {}
    }

    /** One-to-one shadowing of observations and forwarding of the declared action. */
    private static final class BuildingModel extends DigitalTwinModel {
        private final BoptestPhysical physical;

        private BuildingModel(BoptestPhysical physical) {
            super("building-shadowing");
            this.physical = physical;
        }

        // The digital adapter reaches physical history and the clock through the model.
        private Map<String, Object> history(String key, double start, double end) throws Exception {
            return physical.history(key, start, end);
        }

        private List<Map<String, Object>> actionLog() {
            return physical.actionLog();
        }

        private Object advanceTime() throws Exception {
            return physical.advanceTime();
        }
        @Override protected void onDigitalTwinBound(Map<String, PhysicalAssetDescription> descriptions) {
            try {
                digitalTwinStateManager.startStateTransaction();
                for (PhysicalAssetDescription pad : descriptions.values()) {
                    for (PhysicalAssetProperty<?> p : pad.getProperties()) {
                        digitalTwinStateManager.createProperty(new DigitalTwinStateProperty<>(p.getKey(), p.getInitialValue()));
                        observePhysicalAssetProperty(p);
                    }
                    for (PhysicalAssetAction a : pad.getActions()) {
                        digitalTwinStateManager.enableAction(new DigitalTwinStateAction(a.getKey(), a.getType(), a.getContentType()));
                    }
                }
                digitalTwinStateManager.commitStateTransaction();
                observeDigitalActionEvents();
                notifyShadowingSync();
            } catch (Exception e) { throw new IllegalStateException(e); }
        }
        @Override protected void onPhysicalAssetPropertyVariation(PhysicalAssetPropertyWldtEvent<?> event) {
            try {
                digitalTwinStateManager.startStateTransaction();
                digitalTwinStateManager.updateProperty(new DigitalTwinStateProperty<>(event.getPhysicalPropertyId(), event.getBody()));
                digitalTwinStateManager.commitStateTransaction();
            } catch (Exception e) { throw new IllegalStateException(e); }
        }
        @Override protected void onDigitalActionEvent(DigitalActionWldtEvent<?> event) {
            try { publishPhysicalAssetActionWldtEvent(event.getActionKey(), event.getBody()); }
            catch (Exception e) { throw new IllegalStateException(e); }
        }
        @Override protected void onCreate() {}
        @Override protected void onStart() {}
        @Override protected void onStop() {}
        @Override protected void onDigitalTwinUnBound(Map<String, PhysicalAssetDescription> d, String error) { notifyShadowingOutOfSync(); }
        @Override protected void onPhysicalAdapterBidingUpdate(String id, PhysicalAssetDescription d) {}
        @Override protected void onPhysicalAssetEventNotification(PhysicalAssetEventWldtEvent<?> e) {}
        @Override protected void onPhysicalAssetRelationshipEstablished(PhysicalAssetRelationshipInstanceCreatedWldtEvent<?> e) {}
        @Override protected void onPhysicalAssetRelationshipDeleted(PhysicalAssetRelationshipInstanceDeletedWldtEvent<?> e) {}
        @Override protected void onAugmentationFunctionError(String h, String f, AugmentationFunctionError e) {}
        @Override protected void onAugmentationFunctionResultEvent(String h, String f, AugmentationFunctionResultList r) {}
        @Override protected void onAugmentationNewFunctionAvailable(String h, AugmentationFunction f) {}
        @Override protected void onAugmentationFunctionUnAvailable(String h, AugmentationFunction f) {}
        @Override protected void onAugmentationFunctionListAvailable(String h, List<AugmentationFunction> f) {}
    }

    /**
     * Agent-facing state is read from WLDT snapshots, not directly from BOPTEST.
     * History is an explicit mediated service. Admin endpoints are runner-only.
     */
    private static final class TwinHttp extends DigitalAdapter<Void> {
        private static final long SYNC_WAIT_NANOS = TimeUnit.SECONDS.toNanos(5);
        private static final long SYNC_POLL_MS = 5;

        private final BuildingModel model;
        private final HttpServer server;
        private final ExecutorService executor = Executors.newFixedThreadPool(4);
        private volatile Map<String, Object> state = Map.of();
        private volatile boolean synced;

        private TwinHttp(int port, BuildingModel model) throws Exception {
            super("building-http");
            this.model = model;
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 0);
            server.setExecutor(executor);
            server.createContext("/", this::handle);
        }
        private synchronized void merge(DigitalTwinStateValues values) {
            Map<String, Object> next = new LinkedHashMap<>(state);
            next.putAll(values.getPropertyValues());
            state = Collections.unmodifiableMap(next);
        }
        private Map<String, Object> reading(String key) {
            if (!state.containsKey(key)) {
                throw new IllegalArgumentException("Unknown property " + key);
            }
            return Map.of("value", state.get(key), "unit", unit(key), "simulationTime", state.get("simulationTime"));
        }

        private void handle(HttpExchange x) {
            try {
                String path = x.getRequestURI().getPath();
                boolean admin = path.startsWith("/admin/");
                if (admin && !("Bearer " + TOKEN).equals(x.getRequestHeaders().getFirst("Authorization"))) {
                    reply(x, HTTP_FORBIDDEN, Map.of("error", "Forbidden"));
                    return;
                }
                String method = x.getRequestMethod();
                if (!synced) {
                    reply(x, HTTP_UNAVAILABLE, Map.of("error", "DT not synchronized"));
                    return;
                }
                if (method.equals("GET") && path.equals("/description")) {
                    List<Object> properties = new ArrayList<>();
                    state.keySet().stream().sorted().forEach(k -> properties.add(Map.of("key", k, "unit", unit(k))));
                    reply(x, HTTP_OK, Map.of("id", "building-1", "properties", properties,
                        "actions", List.of(Map.of("key", SETPOINT_ACTION, "unit", "Cel",
                            "min", MIN_SETPOINT, "max", MAX_SETPOINT)),
                        "clock", "Runner-controlled. Actions are queued until next advance.",
                        "history", "Sample history, inclusive start/end in simulation seconds."));
                    return;
                }
                if (method.equals("GET") && path.equals("/state")) {
                    Map<String, Object> properties = new LinkedHashMap<>();
                    state.keySet().forEach(k -> properties.put(k, reading(k)));
                    reply(x, HTTP_OK, Map.of("id", "building-1", "properties", properties));
                    return;
                }
                if (method.equals("GET") && path.startsWith("/properties/")) {
                    reply(x, HTTP_OK, reading(path.substring("/properties/".length())));
                    return;
                }
                Map<String, Object> body = method.equals("POST")
                    ? map(JSON.readValue(x.getRequestBody(), Object.class)) : Map.of();
                if (method.equals("POST") && path.equals("/history")) {
                    reply(x, HTTP_OK, model.history((String) body.get("property"),
                        number(body.get("start")), number(body.get("end"))));
                    return;
                }
                if (method.equals("POST") && path.equals("/actions/" + SETPOINT_ACTION)) {
                    double value = number(body.get("value"));
                    checkSetpoint(value);
                    int before = model.actionLog().size();
                    // Dispatch through WLDT Digital -> Model -> Physical event path.
                    publishDigitalActionWldtEvent(SETPOINT_ACTION, Map.of("value", value));
                    long deadline = System.nanoTime() + SYNC_WAIT_NANOS;
                    while (model.actionLog().size() <= before && System.nanoTime() < deadline) {
                        Thread.sleep(SYNC_POLL_MS);
                    }
                    List<Map<String, Object>> log = model.actionLog();
                    if (log.size() <= before) {
                        throw new IllegalStateException("Action dispatch timeout");
                    }
                    reply(x, HTTP_ACCEPTED, log.get(log.size() - 1));
                    return;
                }
                if (method.equals("GET") && path.equals("/admin/actions")) {
                    reply(x, HTTP_OK, model.actionLog());
                    return;
                }
                if (method.equals("POST") && path.equals("/admin/advance")) {
                    Object time = model.advanceTime();
                    // Allow asynchronous shadowing to catch up before reporting clock advance.
                    long deadline = System.nanoTime() + SYNC_WAIT_NANOS;
                    while (!Objects.equals(state.get("simulationTime"), time) &&
                           System.nanoTime() < deadline) {
                        if (state.get("simulationTime") instanceof Number n && n.doubleValue() == number(time)) {
                            break;
                        }
                        Thread.sleep(SYNC_POLL_MS);
                    }
                    reply(x, HTTP_OK, Map.of("simulationTime", time));
                    return;
                }
                reply(x, HTTP_NOT_FOUND, Map.of("error", "Unknown endpoint or method"));
            } catch (IllegalArgumentException e) {
                try { reply(x, HTTP_BAD_REQUEST, Map.of("error", String.valueOf(e.getMessage()))); } catch (Exception ignored) {}
            } catch (Exception e) {
                e.printStackTrace();
                try { reply(x, HTTP_INTERNAL_ERROR, Map.of("error", e.toString())); } catch (Exception ignored) {}
            } finally { x.close(); }
        }
        private void reply(HttpExchange x, int status, Object data) throws Exception {
            byte[] bytes = JSON.writeValueAsBytes(data);
            x.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
            x.getResponseHeaders().set("Cache-Control", "no-store");
            x.sendResponseHeaders(status, bytes.length);
            x.getResponseBody().write(bytes);
        }
        @Override public void onAdapterStart() { server.start(); }
        @Override public void onAdapterStop() {
            synced = false;
            stopServer();
        }

        private void stopServer() {
            server.stop(0);
            executor.shutdownNow();
        }
        @Override public void onDigitalTwinSync(DigitalTwinStateDescription d, DigitalTwinStateValues v) { merge(v); synced = true; }
        @Override public void onDigitalTwinUnSync(DigitalTwinStateDescription d, DigitalTwinStateValues v) { synced = false; }
        @Override protected void onStateDescriptionUpdate(DigitalTwinStateDescription d, List<DigitalTwinStateChange> c) {}
        @Override protected void onStateValuesUpdate(DigitalTwinStateValues v, List<DigitalTwinStateChange> c) { merge(v); }
        @Override protected void onEventNotificationReceived(DigitalTwinStateEventNotification<?> e) {}
        @Override public void onDigitalTwinCreate() {}
        @Override public void onDigitalTwinStart() {}
        @Override public void onDigitalTwinStop() { synced = false; }
        @Override public void onDigitalTwinDestroy() { synced = false; }
    }
}
