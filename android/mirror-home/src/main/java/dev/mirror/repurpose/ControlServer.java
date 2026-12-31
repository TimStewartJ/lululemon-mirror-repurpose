package dev.mirror.repurpose;

import android.content.Context;
import android.content.Intent;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;

import fi.iki.elonen.NanoHTTPD;

public final class ControlServer extends NanoHTTPD {
    private static final String TAG = "ControlServer";
    private static final int MAX_BODY_BYTES = 64 * 1024;
    private static final int UPCOMING_OFFSET_CHANGES = 8;

    private final Context context;
    private final BackgroundVideoLibrary backgroundVideos;
    private final BackgroundVideoProvisioner backgroundVideoProvisioner;
    private final ConfigStore configStore;
    private final AutomationManager automation;
    private final BoardStore board;
    private final Moments moments = Moments.getInstance();
    private final MediaPlaybackManager media;
    private final SoundManager sound;
    private final MirrorBinderClient mirror;
    private final DeviceControls controls;
    private final NoteStore notes;
    private final PairingManager pairing;
    private final PhotoLibrary photos;
    private final SystemHelperClient systemHelper;
    private final VoiceManager voice;
    private final AssistantManager assistant;
    private final WeatherProvider weather;
    private final WifiProvisioner wifi;
    private final WifiDirectOnboarding wifiDirect;
    private final ScanGuard scanGuard;

    public ControlServer(Context context, int port) {
        super(port);
        this.context = context.getApplicationContext();
        backgroundVideos = BackgroundVideoLibrary.getInstance(context);
        configStore = new ConfigStore(context);
        automation = AutomationManager.getInstance(context);
        board = BoardStore.getInstance(context);
        media = MediaPlaybackManager.getInstance(context);
        sound = SoundManager.getInstance(context);
        mirror = MirrorBinderClient.getInstance(context);
        controls = DeviceControls.getInstance(context);
        notes = NoteStore.getInstance(context);
        pairing = PairingManager.getInstance(context);
        backgroundVideoProvisioner = new BackgroundVideoProvisioner(context, pairing);
        photos = new PhotoLibrary(context);
        systemHelper = SystemHelperClient.getInstance(context);
        voice = VoiceManager.getInstance(context);
        assistant = AssistantManager.getInstance(context);
        weather = WeatherProvider.getInstance(context);
        wifi = new WifiProvisioner(context);
        wifiDirect = WifiDirectOnboarding.getInstance(context);
        scanGuard = ScanGuard.getInstance(context);
    }

    @Override
    public Response serve(IHTTPSession session) {
        Response response = route(session);
        if (changesGlass(session.getMethod(), session.getUri(), response.getStatus().getRequestStatus())) {
            GlassCaption.changed();
        }
        return response;
    }

    /** Whether a request that was answered this way changed something that the glass shows. */
    static boolean changesGlass(Method method, String uri, int status) {
        if (status < 200 || status >= 300 || uri == null
                || Method.GET.equals(method) || Method.HEAD.equals(method) || Method.OPTIONS.equals(method)) {
            return false;
        }
        // Not the parts of a film on their way in: there are hundreds, and none of them shows.
        return (uri.startsWith("/api/v1/dashboard/")
                || uri.startsWith("/api/v1/board")
                || uri.startsWith("/api/v1/moments")
                || uri.startsWith("/api/v1/notes")
                || uri.startsWith("/api/v1/weather")
                || uri.startsWith("/api/v1/background-videos"))
                && !uri.startsWith("/api/v1/background-videos/upload/");
    }

    /** The socket of the request this thread serves, so a stalled transfer can be cut off. */
    private static final ThreadLocal<java.net.Socket> CLIENT_SOCKET = new ThreadLocal<>();

    @Override
    protected ClientHandler createClientHandler(final java.net.Socket socket, java.io.InputStream input) {
        return new ClientHandler(input, socket) {
            @Override
            public void run() {
                CLIENT_SOCKET.set(socket);
                try {
                    super.run();
                } finally {
                    CLIENT_SOCKET.remove();
                }
            }
        };
    }

    private Response route(IHTTPSession session) {
        if (Method.OPTIONS.equals(session.getMethod())) {
            return error(Response.Status.METHOD_NOT_ALLOWED, "Cross-origin requests are disabled");
        }

        String uri = session.getUri();
        try {
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/photos/slideshow".equals(uri)
                    && isLoopback(session)) {
                return response(
                        Response.Status.OK,
                        new JSONObject().put("photos", photos.list()));
            }
            if (Method.GET.equals(session.getMethod())
                    && uri.startsWith("/photos/")
                    && isLoopback(session)) {
                String rest = uri.substring("/photos/".length());
                if (rest.endsWith("/thumbnail")) {
                    return serveScaledPhoto(
                            rest.substring(0, rest.length() - "/thumbnail".length()),
                            PhotoLibrary.THUMBNAIL_EDGE);
                }
                if (rest.endsWith("/display")) {
                    return serveScaledPhoto(
                            rest.substring(0, rest.length() - "/display".length()),
                            PhotoLibrary.DISPLAY_EDGE);
                }
                return servePhoto(rest);
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/dashboard/runtime".equals(uri)
                    && isLoopback(session)) {
                return response(Response.Status.OK, dashboardRuntime());
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/dashboard/layout".equals(uri)
                    && isLoopback(session)) {
                return response(
                        Response.Status.OK,
                        configStore.getDashboardLayout().toJson());
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/notes".equals(uri)
                    && isLoopback(session)) {
                return response(Response.Status.OK, notesDocument());
            }
            if (BoardApi.handles(uri)) {
                // The board answers for itself, refusals included; see BoardApi.
                return boardReply(session, uri);
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/moments".equals(uri)
                    && (isLoopback(session) || authorized(session))) {
                return response(Response.Status.OK, moments.document(System.currentTimeMillis()));
            }
            if (Method.DELETE.equals(session.getMethod())
                    && uri.startsWith("/api/v1/moments/")
                    && isLoopback(session)) {
                // The glass says that a moment made room for a newer one.
                return momentsReply(session, uri);
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/dashboard/ambient-video".equals(uri)) {
                return response(
                        Response.Status.OK,
                        ambientVideoStatus(isLoopback(session) || authorized(session)));
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/background-videos/bootstrap".equals(uri)) {
                return response(
                        Response.Status.OK,
                        new JSONObject().put(
                                "available",
                                backgroundVideoProvisioner.available()));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/background-videos/bootstrap".equals(uri)) {
                return provisionBackgroundVideoClient(session);
            }
            if (Method.GET.equals(session.getMethod())) {
                Response asset = controlAsset(uri);
                if (asset != null) {
                    return asset;
                }
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/bootstrap".equals(uri)) {
                return response(Response.Status.OK, bootstrap());
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/status".equals(uri)
                    && (isLoopback(session) || authorized(session))) {
                return response(Response.Status.OK, status());
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/health".equals(uri)
                    && (isLoopback(session) || authorized(session))) {
                return response(
                        Response.Status.OK,
                        HealthReport.build(context, configStore, pairing, automation));
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/pair".equals(uri)) {
                return pair(readJson(session));
            }
            if (!authorized(session)) {
                return error(Response.Status.UNAUTHORIZED, "Authentication required");
            }
            if ("/api/v1/moments".equals(uri) || uri.startsWith("/api/v1/moments/")) {
                return momentsReply(session, uri);
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/background-videos/bootstrap/confirm".equals(uri)) {
                try {
                    boolean confirmed =
                            backgroundVideoProvisioner.confirm(bearerToken(session));
                    return confirmed
                            ? response(
                                    Response.Status.OK,
                                    new JSONObject().put("confirmed", true))
                            : error(
                                    Response.Status.FORBIDDEN,
                                    "Background video bootstrap confirmation failed");
                } catch (IllegalStateException error) {
                    return error(Response.Status.INTERNAL_ERROR, error.getMessage());
                }
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/background-videos".equals(uri)) {
                return response(Response.Status.OK, backgroundVideos.document());
            }
            if (Method.PUT.equals(session.getMethod())
                    && uri.startsWith("/api/v1/background-videos/upload/")) {
                return uploadBackgroundVideo(
                        session,
                        uri.substring("/api/v1/background-videos/upload/".length()));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/background-videos/rollback".equals(uri)) {
                return rollbackBackgroundVideo();
            }
            if (Method.PUT.equals(session.getMethod())
                    && "/api/v1/background-videos/schedule".equals(uri)) {
                return updateBackgroundVideoSchedule(readJson(session));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/background-videos/schedule/resume".equals(uri)) {
                return resumeBackgroundVideoSchedule();
            }
            if (Method.POST.equals(session.getMethod())
                    && uri.startsWith("/api/v1/background-videos/")
                    && uri.endsWith("/activate")) {
                return activateBackgroundVideo(uri.substring(
                        "/api/v1/background-videos/".length(),
                        uri.length() - "/activate".length()));
            }
            if (Method.DELETE.equals(session.getMethod())
                    && uri.startsWith("/api/v1/background-videos/")) {
                return deleteBackgroundVideo(
                        uri.substring("/api/v1/background-videos/".length()));
            }
            if (Method.GET.equals(session.getMethod())
                    && uri.startsWith("/api/v1/background-videos/")
                    && uri.endsWith("/poster")) {
                return serveBackgroundVideoPoster(uri.substring(
                        "/api/v1/background-videos/".length(),
                        uri.length() - "/poster".length()));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/dashboard".equals(uri)) {
                return response(
                        Response.Status.OK,
                        new JSONObject().put("url", configStore.getDashboardUrl()));
            }
            if (Method.PUT.equals(session.getMethod()) && "/api/v1/dashboard".equals(uri)) {
                return updateDashboard(readJson(session));
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/dashboard/layout".equals(uri)) {
                return response(
                        Response.Status.OK,
                        configStore.getDashboardLayout().toJson());
            }
            if (Method.PUT.equals(session.getMethod())
                    && "/api/v1/dashboard/layout".equals(uri)) {
                return updateDashboardLayout(readJson(session));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/dashboard/layout/validate".equals(uri)) {
                return response(
                        Response.Status.OK,
                        DashboardLayoutConfig.parse(readJson(session)).toJson());
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/dashboard/layout/reset".equals(uri)) {
                configStore.resetDashboardLayout();
                notifyConfigurationChanged();
                return response(
                        Response.Status.OK,
                        configStore.getDashboardLayout().toJson());
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/notes".equals(uri)) {
                return response(Response.Status.OK, notesDocument());
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/notes".equals(uri)) {
                return addNote(readJson(session));
            }
            if (Method.PUT.equals(session.getMethod()) && uri.startsWith("/api/v1/notes/")) {
                return updateNote(uri.substring("/api/v1/notes/".length()), readJson(session));
            }
            if (Method.DELETE.equals(session.getMethod())
                    && uri.startsWith("/api/v1/notes/")) {
                boolean deleted = notes.delete(uri.substring("/api/v1/notes/".length()));
                return response(
                        deleted ? Response.Status.OK : Response.Status.NOT_FOUND,
                        new JSONObject().put("deleted", deleted).put("version", notes.version()));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/preferences".equals(uri)) {
                return response(Response.Status.OK, preferences());
            }
            if (Method.PUT.equals(session.getMethod()) && "/api/v1/preferences".equals(uri)) {
                return updatePreferences(readJson(session));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/automation".equals(uri)) {
                return response(Response.Status.OK, automation.snapshot());
            }
            if (Method.PUT.equals(session.getMethod()) && "/api/v1/automation".equals(uri)) {
                return updateAutomation(readJson(session));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/automation/sleep".equals(uri)) {
                automation.setManualSleeping(true);
                return response(Response.Status.OK, automation.snapshot());
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/automation/wake".equals(uri)) {
                automation.setManualSleeping(false);
                return response(Response.Status.OK, automation.snapshot());
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/voice".equals(uri)) {
                return response(Response.Status.OK, voice.snapshot());
            }
            if (Method.PUT.equals(session.getMethod()) && "/api/v1/voice".equals(uri)) {
                return updateVoice(readJson(session));
            }
            if (Method.PUT.equals(session.getMethod()) && "/api/v1/voice/model".equals(uri)) {
                return uploadVoiceModel(session);
            }
            if (Method.DELETE.equals(session.getMethod()) && "/api/v1/voice/model".equals(uri)) {
                voice.removeModel();
                return response(Response.Status.OK, voice.snapshot());
            }
            if (BuildConfig.DEBUG
                    && Method.POST.equals(session.getMethod())
                    && "/api/v1/voice/test/sentence".equals(uri)) {
                // The validation suite speaks to a debug build; a release has no such door.
                JSONObject sentence = readJson(session);
                try {
                    voice.injectSentence(
                            sentence.optString("text", ""), sentence.optDouble("confidence", 1.0));
                } catch (IOException notListening) {
                    return error(Response.Status.CONFLICT, notListening.getMessage());
                }
                return response(Response.Status.ACCEPTED, new JSONObject().put("accepted", true));
            }
            if (BuildConfig.DEBUG
                    && Method.POST.equals(session.getMethod())
                    && "/api/v1/voice/test/clip".equals(uri)) {
                return hearVoiceClip(session);
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/sound".equals(uri)) {
                return response(Response.Status.OK, sound.snapshot());
            }
            if (Method.PUT.equals(session.getMethod()) && "/api/v1/sound".equals(uri)) {
                return updateSound(readJson(session));
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/sound/chime".equals(uri)) {
                return response(Response.Status.OK, new JSONObject().put("played", voice.chime()));
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/sound/voice".equals(uri)) {
                String silent = assistant.hearVoice();
                return response(Response.Status.OK, new JSONObject()
                        .put("played", silent.isEmpty()).put("detail", silent));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/assistant".equals(uri)) {
                return response(Response.Status.OK, assistant.snapshot());
            }
            if (Method.PUT.equals(session.getMethod()) && "/api/v1/assistant".equals(uri)) {
                return updateAssistant(readJson(session));
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/assistant/say".equals(uri)) {
                return assistantSay(readJson(session));
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/assistant/ask".equals(uri)) {
                return assistantAsk(readJson(session));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/screenshot".equals(uri)) {
                return screenshot(session);
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/weather".equals(uri)) {
                return response(Response.Status.OK, weather.snapshot(true));
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/weather/locations".equals(uri)) {
                java.util.List<String> values = session.getParameters().get("q");
                String query = values == null || values.isEmpty() ? "" : values.get(0);
                return response(Response.Status.OK, weather.searchLocations(query));
            }
            if (Method.PUT.equals(session.getMethod()) && "/api/v1/weather".equals(uri)) {
                weather.update(readJson(session));
                notifyConfigurationChanged();
                return response(Response.Status.OK, weather.snapshot(true));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/weather/refresh".equals(uri)) {
                weather.refreshNow();
                return response(Response.Status.ACCEPTED, weather.snapshot(true));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/wifi/configure".equals(uri)) {
                return configureWifi(readJson(session));
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/wifi/scan-guard".equals(uri)) {
                return response(Response.Status.OK, scanGuard.snapshot());
            }
            if (Method.PUT.equals(session.getMethod())
                    && "/api/v1/wifi/scan-guard".equals(uri)) {
                return updateScanGuard(readJson(session));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/device/inventory".equals(uri)) {
                return response(Response.Status.OK, new DeviceInventory(context).snapshot());
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/device/files".equals(uri)) {
                return deviceFiles(parameter(session, "root"));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/journal".equals(uri)) {
                return journal(session);
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/journal/logs".equals(uri)) {
                return copyLog(readJson(session));
            }
            if (Method.GET.equals(session.getMethod()) && uri.startsWith("/api/v1/journal/logs/")) {
                return logCopy(uri.substring("/api/v1/journal/logs/".length()));
            }
            if (Method.GET.equals(session.getMethod())
                    && "/api/v1/onboarding".equals(uri)) {
                return response(Response.Status.OK, onboardingStatus());
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/onboarding/start".equals(uri)) {
                wifiDirect.start();
                return response(Response.Status.ACCEPTED, onboardingStatus());
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/onboarding/stop".equals(uri)) {
                wifiDirect.stop();
                return response(Response.Status.OK, onboardingStatus());
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/photos".equals(uri)) {
                return response(
                        Response.Status.OK,
                        new JSONObject().put("photos", photos.list()));
            }
            if (Method.GET.equals(session.getMethod())
                    && uri.startsWith("/api/v1/photos/")
                    && uri.endsWith("/thumbnail")) {
                return serveScaledPhoto(uri.substring(
                        "/api/v1/photos/".length(),
                        uri.length() - "/thumbnail".length()),
                        PhotoLibrary.THUMBNAIL_EDGE);
            }
            if (Method.GET.equals(session.getMethod())
                    && uri.startsWith("/api/v1/photos/")
                    && uri.endsWith("/display")) {
                return serveScaledPhoto(uri.substring(
                        "/api/v1/photos/".length(),
                        uri.length() - "/display".length()),
                        PhotoLibrary.DISPLAY_EDGE);
            }
            if (Method.GET.equals(session.getMethod()) && uri.startsWith("/api/v1/photos/")) {
                return servePhoto(uri.substring("/api/v1/photos/".length()));
            }
            if (Method.PUT.equals(session.getMethod()) && uri.startsWith("/api/v1/photos/")) {
                return uploadPhoto(session, uri.substring("/api/v1/photos/".length()));
            }
            if (Method.DELETE.equals(session.getMethod()) && uri.startsWith("/api/v1/photos/")) {
                boolean deleted = photos.delete(uri.substring("/api/v1/photos/".length()));
                return response(
                        deleted ? Response.Status.OK : Response.Status.NOT_FOUND,
                        new JSONObject().put("deleted", deleted));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/control/brightness".equals(uri)) {
                return updateBrightness(readJson(session));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/control/name".equals(uri)) {
                return updateName(readJson(session));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/media/status".equals(uri)) {
                return response(Response.Status.OK, media.snapshot());
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/media/play".equals(uri)) {
                return playMedia(readJson(session));
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/media/pause".equals(uri)) {
                media.pause();
                return response(Response.Status.ACCEPTED, media.snapshot());
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/media/resume".equals(uri)) {
                media.resume();
                return response(Response.Status.ACCEPTED, media.snapshot());
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/media/stop".equals(uri)) {
                media.stop();
                return response(Response.Status.ACCEPTED, media.snapshot());
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/media/seek".equals(uri)) {
                return seekMedia(readJson(session));
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/media/volume".equals(uri)) {
                return setMediaVolume(readJson(session));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/system".equals(uri)) {
                return systemStatus();
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/system/prepare-kiosk".equals(uri)) {
                return prepareKiosk();
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/system/home".equals(uri)) {
                return setHome(readJson(session));
            }
            if (Method.GET.equals(session.getMethod()) && "/api/v1/clients".equals(uri)) {
                return response(
                        Response.Status.OK,
                        new JSONObject().put("clients", pairing.clients()));
            }
            if (Method.POST.equals(session.getMethod())
                    && "/api/v1/clients/revoke".equals(uri)) {
                String clientId = readJson(session).optString("id", "");
                boolean revoked = pairing.revokeClient(clientId);
                return response(
                        revoked ? Response.Status.OK : Response.Status.NOT_FOUND,
                        new JSONObject().put("revoked", revoked));
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/pair/window".equals(uri)) {
                return openPairingWindow();
            }
            if (Method.POST.equals(session.getMethod()) && "/api/v1/pair/revoke".equals(uri)) {
                boolean revoked = pairing.revokeToken(bearerToken(session));
                return response(
                        revoked ? Response.Status.OK : Response.Status.NOT_FOUND,
                        new JSONObject().put("revoked", revoked));
            }
            return error(Response.Status.NOT_FOUND, "Endpoint not found");
        } catch (JSONException error) {
            return error(Response.Status.BAD_REQUEST, "Invalid JSON request");
        } catch (IOException | ResponseException error) {
            return error(Response.Status.BAD_REQUEST, "Unable to read request");
        } catch (RuntimeException error) {
            // Answer instead of dropping the connection, and keep the evidence.
            Log.e(TAG, "Unhandled error serving " + uri, error);
            ApiDiagnostics.recordUnhandled(session.getMethod().name(), uri, error);
            return error(Response.Status.INTERNAL_ERROR, "Mirror Home could not complete the request");
        }
    }

    private JSONObject status() throws JSONException {
        WifiManager manager =
                (WifiManager) context.getSystemService(Context.WIFI_SERVICE);
        WifiInfo info = manager == null ? null : manager.getConnectionInfo();
        JSONObject wifiStatus = new JSONObject();
        if (info != null && info.getNetworkId() >= 0) {
            wifiStatus.put("connected", true);
            wifiStatus.put("ssid", WifiProvisioner.cleanSsid(info.getSSID()));
            wifiStatus.put("ipAddress", WifiProvisioner.ipAddress(info.getIpAddress()));
        } else {
            wifiStatus.put("connected", false);
        }
        wifiStatus.put("scanGuard", scanGuard.summary());

        long now = System.currentTimeMillis();
        UtcOffsetTimeline clock = configStore.getUtcOffsetTimeline();
        JSONObject result = new JSONObject();
        result.put("apiVersion", 1);
        result.put("appVersion", BuildConfig.VERSION_NAME);
        result.put("deviceUptimeSeconds", SystemClock.elapsedRealtime() / 1000L);
        result.put("restart", RestartAdvice.snapshot());
        result.put("paired", pairing.isPaired());
        result.put("displayName", configStore.getDisplayName());
        result.put("timeZone", configStore.getTimeZoneId());
        result.put("utcOffsetMinutes", clock.offsetMinutesAt(now));
        result.put("nextUtcOffsetChange", nextUtcOffsetChange(clock, now));
        result.put("clock24Hour", configStore.isClock24Hour());
        result.put("mirrorBinderConnected", mirror.isConnected());
        result.put("device", controls.capabilities());
        result.put("systemHelperConnected", systemHelper.isConnected());
        Integer brightness = automation.isSleeping()
                ? Integer.valueOf(0)
                : controls.getBrightness();
        result.put("brightness", brightness == null ? JSONObject.NULL : brightness);
        result.put("wifi", wifiStatus);
        String address = LanAddress.current(context);
        result.put("address", address.isEmpty() ? JSONObject.NULL : address);
        result.put("media", media.snapshot());
        result.put("ambientVideo", media.ambientSnapshot());
        result.put("backgroundVideos", backgroundVideos.selectionSnapshot());
        result.put("automation", automation.snapshot());
        result.put("voice", voice.summary());
        result.put("sound", sound.snapshot());
        result.put("assistant", assistant.summary());
        result.put("weather", weather.snapshot(false));
        result.put("notesVersion", notes.version());
        result.put("boardVersion", board.version());
        result.put("momentsVersion", moments.version(now));
        return result;
    }

    /** What is on the glass for a while: see {@link Moments}. */
    private Response momentsReply(IHTTPSession session, String uri)
            throws IOException, ResponseException, JSONException {
        long now = System.currentTimeMillis();
        String id = uri.length() > "/api/v1/moments/".length() ? uri.substring("/api/v1/moments/".length()) : null;
        if (Method.POST.equals(session.getMethod()) && id == null) {
            try {
                JSONObject body = readJson(session);
                boolean replaced = moments.shows(body.optString("id", ""), now);
                JSONObject moment = moments.put(body, now);
                // Whoever put it there learns whether it took another's place, and whether anyone can see it.
                return response(
                        replaced ? Response.Status.OK : Response.Status.CREATED,
                        new JSONObject()
                                .put("moment", moment)
                                .put("replaced", replaced)
                                .put("shown", !automation.isSleeping()));
            } catch (Moments.Refusal refusal) {
                return response(
                        Response.Status.BAD_REQUEST,
                        new JSONObject().put("error", refusal.getMessage()).put("field", refusal.field));
            }
        }
        if (Method.DELETE.equals(session.getMethod())) {
            if (id == null) {
                return response(Response.Status.OK, new JSONObject().put("removed", moments.clear()));
            }
            boolean removed = moments.remove(id, now);
            return response(
                    removed ? Response.Status.OK : Response.Status.NOT_FOUND,
                    new JSONObject().put("removed", removed ? 1 : 0));
        }
        return error(Response.Status.METHOD_NOT_ALLOWED, "Moments take GET, POST and DELETE");
    }

    private JSONObject bootstrap() throws JSONException {
        return new JSONObject()
                .put("apiVersion", 1)
                .put("appVersion", BuildConfig.VERSION_NAME)
                .put("displayName", configStore.getDisplayName())
                .put("paired", pairing.isPaired())
                .put("pairingOpen", pairing.isOpen());
    }

    private JSONObject dashboardRuntime() throws JSONException {
        JSONObject runtime = status();
        // The built-in dashboard polls this to draw its pairing widget, which
        // is what puts the code on the glass and so opens pairing.
        boolean widgetShown = configStore.getDashboardUrl().isEmpty()
                && configStore.getDashboardLayout().showsWidget("pairing");
        String code = widgetShown ? pairing.displayCode() : pairing.codeOnDisplay();
        if (code != null) {
            runtime.put("pairingCode", code);
        }
        runtime.put("controlUrl", controlUrl());
        return runtime;
    }

    private Response openPairingWindow() throws JSONException {
        PairingManager.PairingWindow window = pairing.openWindow();
        return response(
                Response.Status.OK,
                new JSONObject()
                        .put("code", window.code)
                        .put("expiresInSeconds", window.expiresInSeconds)
                        .put(
                                "expiresAt",
                                System.currentTimeMillis() + window.expiresInSeconds * 1000L));
    }

    private static Response pairingError(
            Response.Status status,
            String reason,
            String message,
            long retryAfterSeconds) throws JSONException {
        JSONObject body = new JSONObject().put("error", message).put("reason", reason);
        if (retryAfterSeconds > 0) {
            body.put("retryAfterSeconds", retryAfterSeconds);
        }
        Response result = response(status, body);
        if (retryAfterSeconds > 0) {
            result.addHeader("Retry-After", Long.toString(retryAfterSeconds));
        }
        return result;
    }

    static String waitDescription(long seconds) {
        if (seconds < 90) {
            return seconds + (seconds == 1 ? " second" : " seconds");
        }
        long minutes = (seconds + 59) / 60;
        return minutes + " minutes";
    }

    private JSONObject ambientVideoStatus(boolean fullDiagnostics) throws JSONException {
        JSONObject video = media.ambientSnapshot();
        if (!fullDiagnostics) {
            video = new JSONObject()
                    .put("enabled", video.optBoolean("enabled"))
                    .put("state", video.optString("state"))
                    .put("playing", video.optBoolean("playing"))
                    .put("firstFrameRendered", video.optBoolean("firstFrameRendered"))
                    .put("width", video.optInt("width"))
                    .put("height", video.optInt("height"))
                    .put("frameRate", video.optDouble("frameRate"))
                    .put("droppedFrames", video.optInt("droppedFrames"))
                    .put("droppedFramePercent", video.optDouble("droppedFramePercent"));
        }
        return new JSONObject()
                .put("video", video)
                .put(
                        "selection",
                        fullDiagnostics
                                ? backgroundVideos.selectionSnapshot()
                                : backgroundVideos.publicSelectionSnapshot())
                .put(
                        "dashboard",
                        fullDiagnostics
                                ? DashboardDiagnostics.snapshot()
                                : DashboardDiagnostics.publicSnapshot());
    }

    private Response provisionBackgroundVideoClient(IHTTPSession session)
            throws JSONException {
        if (!backgroundVideoProvisioner.available()) {
            return error(
                    Response.Status.CONFLICT,
                    "Background video bootstrap is unavailable or already used");
        }
        PairingManager.PairingResult result;
        try {
            result = backgroundVideoProvisioner.provision(
                    session.getHeaders().get("x-background-video-bootstrap"));
        } catch (IllegalStateException error) {
            return error(Response.Status.INTERNAL_ERROR, error.getMessage());
        }
        if (result == null) {
            return error(
                    Response.Status.UNAUTHORIZED,
                    "Invalid background video bootstrap token");
        }
        return response(
                Response.Status.OK,
                new JSONObject()
                        .put("token", result.token)
                        .put("clientId", result.clientId)
                        .put("clientName", result.clientName));
    }

    private Response pair(JSONObject body) throws JSONException {
        PairingManager.PairingAttempt attempt = pairing.pair(
                body.optString("code", null),
                body.optString("name", "Device"));
        switch (attempt.outcome) {
            case CLOSED:
                return pairingError(
                        Response.Status.FORBIDDEN,
                        "closed",
                        "The mirror is not showing a pairing code. On a paired device, "
                                + "open Settings > Paired devices and choose Show code.",
                        0L);
            case LOCKED:
                return pairingError(
                        Response.Status.TOO_MANY_REQUESTS,
                        "locked",
                        "Too many wrong codes. Try again in "
                                + waitDescription(attempt.retryAfterSeconds) + ".",
                        attempt.retryAfterSeconds);
            case WRONG_CODE:
                return pairingError(
                        Response.Status.UNAUTHORIZED,
                        "wrong-code",
                        "That code is not right. Check the code and try again.",
                        0L);
            case FULL:
                return pairingError(
                        Response.Status.CONFLICT,
                        "full",
                        "This mirror has as many paired devices as it allows. "
                                + "Revoke one in Settings > Paired devices first.",
                        0L);
            default:
                break;
        }
        PairingManager.PairingResult result = attempt.result;
        String timeZone = body.optString("timeZone", "");
        if (InputValidator.validTimeZone(timeZone)) {
            try {
                saveClock(timeZone, body.optInt("utcOffsetMinutes", 0), body);
            } catch (IllegalArgumentException ignored) {
                // Pairing already succeeded; a malformed clock keeps the saved one.
            }
        }
        notifyConfigurationChanged();
        return response(
                Response.Status.OK,
                new JSONObject()
                        .put("token", result.token)
                        .put("clientId", result.clientId)
                        .put("clientName", result.clientName));
    }

    private Response updateDashboard(JSONObject body) throws JSONException {
        String url = body.optString("url", "");
        if (!InputValidator.validDashboardUrl(url)) {
            return error(Response.Status.BAD_REQUEST, "Dashboard URL must use HTTP or HTTPS");
        }
        configStore.setDashboardUrl(url);
        notifyConfigurationChanged();
        return response(Response.Status.OK, new JSONObject().put("url", url));
    }

    private Response updateDashboardLayout(JSONObject body) throws JSONException {
        DashboardLayoutConfig layout = DashboardLayoutConfig.parse(body);
        configStore.setDashboardLayout(layout);
        notifyConfigurationChanged();
        return response(Response.Status.OK, layout.toJson());
    }

    private JSONObject notesDocument() throws JSONException {
        return new JSONObject()
                .put("notes", notes.list())
                .put("version", notes.version())
                .put("maxLength", NoteBook.MAX_TEXT_LENGTH)
                .put("maxNotes", NoteBook.MAX_NOTES);
    }

    private Response addNote(JSONObject body) throws JSONException {
        try {
            JSONObject note = notes.add(noteText(body));
            return response(
                    Response.Status.CREATED,
                    new JSONObject().put("note", note).put("version", notes.version()));
        } catch (IllegalArgumentException error) {
            return error(Response.Status.BAD_REQUEST, error.getMessage());
        }
    }

    private Response updateNote(String id, JSONObject body) throws JSONException {
        try {
            JSONObject note = notes.update(id, noteText(body));
            if (note == null) {
                return error(Response.Status.NOT_FOUND, "Note not found");
            }
            return response(
                    Response.Status.OK,
                    new JSONObject().put("note", note).put("version", notes.version()));
        } catch (IllegalArgumentException error) {
            return error(Response.Status.BAD_REQUEST, error.getMessage());
        }
    }

    private static String noteText(JSONObject body) {
        return body.isNull("text") ? null : body.optString("text");
    }

    private Response boardReply(final IHTTPSession session, String uri) {
        Map<String, String> query = new HashMap<>();
        for (Map.Entry<String, java.util.List<String>> parameter
                : session.getParameters().entrySet()) {
            if (!parameter.getValue().isEmpty()) {
                query.put(parameter.getKey(), parameter.getValue().get(0));
            }
        }
        String clientName = pairing.clientName(bearerToken(session));
        /* A paired device's body is read here, before the board is locked for
           the request, so that a slow sender cannot hold up the glass. */
        JSONObject parsed = null;
        Exception unreadable = null;
        Method method = session.getMethod();
        if (clientName != null
                && (Method.POST.equals(method) || Method.PUT.equals(method)
                        || Method.PATCH.equals(method))) {
            try {
                parsed = readBoardJson(session);
            } catch (IOException | JSONException error) {
                unreadable = error;
            }
        }
        final JSONObject body = parsed;
        final Exception failure = unreadable;
        BoardApi.Reply reply = board.handle(
                method.name(),
                uri,
                query,
                new BoardApi.BodyReader() {
                    @Override
                    public JSONObject read() throws IOException, JSONException {
                        if (failure instanceof JSONException) {
                            throw (JSONException) failure;
                        }
                        if (failure != null || body == null) {
                            throw new IOException(
                                    failure == null ? "No body was read" : failure.getMessage());
                        }
                        return body;
                    }
                },
                new BoardApi.Caller(clientName != null, isLoopback(session), clientName),
                boardNotice());
        Response response = newFixedLengthResponse(
                boardStatus(reply.status),
                "application/json; charset=utf-8",
                reply.body.toString());
        response.addHeader("Cache-Control", "no-store");
        return response;
    }

    /* Why a posted item would not be seen, in words for whoever posted it. */
    private String boardNotice() {
        if (!configStore.getDashboardUrl().isEmpty()) {
            return "The Mirror is showing a web page instead of its own dashboard, so the board "
                    + "is not on the glass. The items are kept.";
        }
        if (!configStore.getDashboardLayout().showsWidget("board")) {
            return "No Board widget is visible on the Mirror, so the board is not on the glass. "
                    + "Someone can turn it on in the controls under Display. The items are kept.";
        }
        return null;
    }

    /* The board reads a body itself, as UTF-8 whatever the Content-Type says.
       NanoHTTPD 2.3.1 keeps no body for PATCH, decodes a POST body as ASCII
       unless the header names a charset, and takes one sent as a form (what
       curl -d does unasked) for parameters; a program's accents would arrive
       as question marks, or its item as empty. */
    private static JSONObject readBoardJson(IHTTPSession session)
            throws IOException, JSONException {
        int length;
        try {
            length = Integer.parseInt(session.getHeaders().get("content-length"));
        } catch (NumberFormatException missing) {
            throw new IOException("Content-Length is required");
        }
        if (length < 0 || length > MAX_BODY_BYTES) {
            throw new IOException("Request body is too large");
        }
        return length == 0
                ? new JSONObject()
                : new JSONObject(RequestText.read(session.getInputStream(), length));
    }

    private static Response.IStatus boardStatus(int status) {
        switch (status) {
            case 200:
                return Response.Status.OK;
            case 201:
                return Response.Status.CREATED;
            case BoardError.UNAUTHORIZED:
                return Response.Status.UNAUTHORIZED;
            case BoardError.NOT_FOUND:
                return Response.Status.NOT_FOUND;
            case BoardError.METHOD_NOT_ALLOWED:
                return Response.Status.METHOD_NOT_ALLOWED;
            case BoardError.CONFLICT:
                return Response.Status.CONFLICT;
            default:
                return Response.Status.BAD_REQUEST;
        }
    }

    private String controlUrl() {
        String address = LanAddress.current(context);
        return address.isEmpty()
                ? "http://127.0.0.1:" + ControlServerService.PORT + "/"
                : "http://" + address + ":" + ControlServerService.PORT + "/";
    }

    private JSONObject preferences() throws JSONException {
        long now = System.currentTimeMillis();
        UtcOffsetTimeline clock = configStore.getUtcOffsetTimeline();
        return new JSONObject()
                .put("timeZone", configStore.getTimeZoneId())
                .put("utcOffsetMinutes", clock.offsetMinutesAt(now))
                .put("utcOffsetChanges", clock.changesJson(now, UPCOMING_OFFSET_CHANGES))
                .put("clockSource", configStore.getClockSource())
                .put("clock24Hour", configStore.isClock24Hour())
                .put("ambientLightAvailable", automation.hasAmbientLightSensor());
    }

    private Response updatePreferences(JSONObject body) throws JSONException {
        String timeZone = body.optString("timeZone", "");
        if (!InputValidator.validTimeZone(timeZone)) {
            return error(Response.Status.BAD_REQUEST, "Unknown IANA time zone");
        }
        try {
            saveClock(timeZone, body.optInt("utcOffsetMinutes", 0), body);
        } catch (IllegalArgumentException error) {
            return error(Response.Status.BAD_REQUEST, error.getMessage());
        }
        configStore.setClock24Hour(body.optBoolean("clock24Hour", false));
        notifyConfigurationChanged();
        return response(Response.Status.OK, preferences());
    }

    /**
     * Saves a client's zone and offset. A client that also lists the upcoming
     * offset changes is followed exactly; one that knows only the offset in
     * force leaves known changes alone when it agrees with them.
     */
    private void saveClock(String timeZone, int offsetMinutes, JSONObject body) {
        if (!UtcOffsetTimeline.validOffset(offsetMinutes)) {
            throw new IllegalArgumentException("Invalid UTC offset");
        }
        if (body.has("utcOffsetChanges") && !body.isNull("utcOffsetChanges")) {
            JSONArray changes = body.optJSONArray("utcOffsetChanges");
            if (changes == null) {
                throw new IllegalArgumentException("UTC offset changes must be a list");
            }
            configStore.setClock(
                    timeZone,
                    offsetMinutes,
                    UtcOffsetTimeline.parse(offsetMinutes, changes));
            return;
        }
        if (timeZone.equals(configStore.getTimeZoneId())
                && configStore.getUtcOffsetMinutes() == offsetMinutes) {
            return;
        }
        configStore.setClock(timeZone, offsetMinutes, null);
    }

    private static Object nextUtcOffsetChange(UtcOffsetTimeline clock, long now)
            throws JSONException {
        JSONArray next = clock.changesJson(now, 1);
        return next.length() == 0 ? JSONObject.NULL : next.get(0);
    }

    private Response updateAutomation(JSONObject body) throws JSONException {
        if (!automation.update(body)) {
            return error(Response.Status.BAD_REQUEST, "Invalid automation settings");
        }
        return response(Response.Status.OK, automation.snapshot());
    }

    private Response configureWifi(JSONObject body) throws JSONException {
        String ssid = body.optString("ssid", null);
        String passphrase = body.optString("passphrase", null);
        boolean hidden = body.optBoolean("hidden", false);
        WifiProvisioner.Result result = wifi.configure(ssid, passphrase, hidden);
        String ipAddress = result.success ? wifi.awaitIpAddress(15_000L) : "";
        if (result.success) {
            wifiDirect.onProvisioned();
        }
        return response(
                result.success ? Response.Status.ACCEPTED : Response.Status.BAD_REQUEST,
                new JSONObject()
                        .put("accepted", result.success)
                        .put("message", result.message)
                        .put(
                                "ipAddress",
                                ipAddress.isEmpty() ? JSONObject.NULL : ipAddress)
                        .put("apiPort", ControlServerService.PORT));
    }

    /** Whether Android may scan for other networks while connected; see {@link ScanGuard}. */
    private Response updateScanGuard(JSONObject body) throws JSONException {
        if (!(body.opt("enabled") instanceof Boolean)) {
            return error(Response.Status.BAD_REQUEST, "enabled must be true or false");
        }
        try {
            scanGuard.setEnabled(body.getBoolean("enabled"), System.currentTimeMillis());
        } catch (IllegalStateException unsupported) {
            return error(Response.Status.CONFLICT, unsupported.getMessage());
        }
        return response(Response.Status.OK, scanGuard.snapshot());
    }

    /** What happened on this Mirror and when; see {@link Journal}. */
    private Response journal(IHTTPSession session) throws JSONException {
        Journal journal = Journal.get(context);
        if (journal == null) {
            return error(Response.Status.NOT_FOUND, "This process keeps no journal");
        }
        long since = 0L;
        int limit = 200;
        try {
            String asked = parameter(session, "since");
            if (!asked.isEmpty()) {
                since = Long.parseLong(asked);
            }
            asked = parameter(session, "limit");
            if (!asked.isEmpty()) {
                limit = Integer.parseInt(asked);
            }
        } catch (NumberFormatException notANumber) {
            return error(Response.Status.BAD_REQUEST, "since and limit must be whole numbers");
        }
        if (since < 0 || limit < 1 || limit > 5000) {
            return error(Response.Status.BAD_REQUEST, "since must not be negative, and limit from 1 to 5000");
        }
        return response(Response.Status.OK, journal.summary()
                .put("events", journal.read(since, parameter(session, "kind"), limit))
                .put("logs", SystemLog.getInstance(context).list())
                .put("wholeLog", SystemLog.whole()));
    }

    /** Keeps a copy of Android's log as it is now; see {@link SystemLog}. */
    private Response copyLog(JSONObject body) throws JSONException {
        Object reason = body.opt("reason");
        if (reason != null && !(reason instanceof String)) {
            return error(Response.Status.BAD_REQUEST, "reason must be text");
        }
        JSONObject copy = SystemLog.getInstance(context)
                .capture(reason == null ? "asked" : (String) reason, System.currentTimeMillis());
        if (copy == null) {
            return error(Response.Status.INTERNAL_ERROR, "The log could not be copied");
        }
        Journal.note(context, "log", "copied", new JSONObject(copy.toString()));
        return response(Response.Status.CREATED, copy);
    }

    /** A tar stream of one allowed folder, written by a background thread as it is read. */
    private Response deviceFiles(String root) throws IOException {
        if (!DeviceInventory.isFileRoot(root)) {
            return error(Response.Status.BAD_REQUEST,
                    "root must be one of " + DeviceInventory.FILE_ROOTS);
        }
        if (!DeviceInventory.beginSending()) {
            return error(Response.Status.CONFLICT, "Files are being sent already");
        }
        android.os.ParcelFileDescriptor[] pipe;
        try {
            pipe = android.os.ParcelFileDescriptor.createPipe();
        } catch (IOException error) {
            DeviceInventory.endSending();
            throw error;
        }
        // A kernel pipe: java.io's piped streams hand bytes over one at a time on Android.
        java.io.InputStream input = new android.os.ParcelFileDescriptor.AutoCloseInputStream(pipe[0]);
        final java.util.concurrent.atomic.AtomicLong moved = new java.util.concurrent.atomic.AtomicLong();
        final java.util.concurrent.atomic.AtomicBoolean finished = new java.util.concurrent.atomic.AtomicBoolean();
        final java.io.OutputStream pipeOut = new android.os.ParcelFileDescriptor.AutoCloseOutputStream(pipe[1]);
        final java.io.OutputStream sink = new java.io.BufferedOutputStream(pipeOut, 256 * 1024);
        final java.io.InputStream source = input;
        // Progress is what the server has taken from the pipe to send: it reads a
        // few kilobytes at a time, and only once the client has taken the last.
        final java.io.InputStream counted = new java.io.FilterInputStream(source) {
            @Override
            public int read(byte[] buffer, int offset, int length) throws IOException {
                int count = super.read(buffer, offset, length);
                if (count > 0) {
                    moved.addAndGet(count);
                }
                return count;
            }

            @Override
            public void close() throws IOException {
                // The server closes the response after its last write; until then
                // the end of the pipe is not the end of the transfer.
                finished.set(true);
                super.close();
            }
        };
        final java.net.Socket client = CLIENT_SOCKET.get();
        final Thread[] holder = new Thread[1];
        // A client that stops reading would otherwise hold the transfer, a server
        // thread and its socket for good: after a minute without progress the
        // socket and both ends of the pipe are closed.
        Thread watchdog = new Thread(() -> {
            long last = -1;
            long stalledSince = android.os.SystemClock.elapsedRealtime();
            while (!finished.get()) {
                long now = android.os.SystemClock.elapsedRealtime();
                long seen = moved.get();
                if (seen != last) {
                    last = seen;
                    stalledSince = now;
                } else if (now - stalledSince > 60_000L) {
                    android.util.Log.w("ControlServer", "Sending " + root + " stalled; ending it");
                    if (client != null) {
                        closeQuietly(client);
                    }
                    closeQuietly(source);
                    closeQuietly(pipeOut);
                    if (holder[0] != null) {
                        holder[0].interrupt();
                    }
                    return;
                }
                try {
                    Thread.sleep(5_000L);
                } catch (InterruptedException stop) {
                    return;
                }
            }
        }, "device-files-watchdog");
        Thread writer = new Thread(() -> {
            android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_BACKGROUND);
            try {
                new DeviceInventory(context).writeFiles(root, sink);
            } catch (IOException | JSONException | RuntimeException error) {
                android.util.Log.w("ControlServer", "Sending " + root + " ended: " + error.getMessage());
            } finally {
                closeQuietly(sink);
                closeQuietly(pipeOut);
                DeviceInventory.endSending();
            }
        }, "device-files");
        holder[0] = writer;
        writer.setUncaughtExceptionHandler((thread, error) -> DeviceInventory.endSending());
        writer.start();
        watchdog.setDaemon(true);
        watchdog.start();
        // NanoHTTPD never closes a response's stream; this one is closed once its
        // last byte is sent, which frees the pipe and tells the watchdog it is over.
        Response result = new Response(Response.Status.OK, "application/x-tar", counted, -1) {
            @Override
            protected void send(java.io.OutputStream outputStream) {
                try {
                    super.send(outputStream);
                } finally {
                    closeQuietly(counted);
                }
            }
        };
        result.addHeader("Cache-Control", "no-store");
        result.addHeader("Content-Disposition",
                "attachment; filename=\"" + root.substring(1) + ".tar\"");
        return result;
    }

    private static void closeQuietly(java.io.Closeable stream) {
        try {
            stream.close();
        } catch (IOException ignored) {
            // Already closed, or the other end has gone.
        }
    }

    private Response logCopy(String name) {
        byte[] text = SystemLog.getInstance(context).read(name);
        if (text == null) {
            return error(Response.Status.NOT_FOUND, "There is no such copy of the log");
        }
        Response result = newFixedLengthResponse(
                Response.Status.OK,
                "text/plain; charset=utf-8",
                new ByteArrayInputStream(text),
                text.length);
        result.addHeader("Cache-Control", "no-store");
        result.addHeader("X-Content-Type-Options", "nosniff");
        return result;
    }

    private static String parameter(IHTTPSession session, String name) {
        java.util.List<String> values = session.getParameters().get(name);
        return values == null || values.isEmpty() ? "" : values.get(0).trim();
    }

    private JSONObject onboardingStatus() throws JSONException {
        WifiDirectOnboarding.Snapshot snapshot = wifiDirect.snapshot();
        return new JSONObject()
                .put("state", snapshot.state)
                .put("active", snapshot.active)
                .put("clientConnected", snapshot.clientConnected);
    }

    private Response uploadPhoto(IHTTPSession session, String encodedName)
            throws IOException, ResponseException, JSONException {
        long contentLength;
        try {
            contentLength = Long.parseLong(session.getHeaders().get("content-length"));
        } catch (Exception error) {
            return error(Response.Status.LENGTH_REQUIRED, "Content-Length is required");
        }
        if (contentLength < 1 || contentLength > PhotoLibrary.MAX_PHOTO_BYTES) {
            return error(Response.Status.BAD_REQUEST, "Photo exceeds the 20 MB limit");
        }
        String contentType = session.getHeaders().get("content-type");
        if (contentType == null || !contentType.toLowerCase(java.util.Locale.US).startsWith("image/")) {
            return error(Response.Status.UNSUPPORTED_MEDIA_TYPE, "An image Content-Type is required");
        }
        Map<String, String> files = new HashMap<>();
        session.parseBody(files);
        String temporaryPath = files.get("content");
        if (temporaryPath == null) {
            return error(Response.Status.BAD_REQUEST, "Photo body is missing");
        }
        String storedName = photos.store(encodedName, new File(temporaryPath), contentLength);
        return response(
                Response.Status.CREATED,
                new JSONObject().put("name", storedName));
    }

    private Response uploadBackgroundVideo(IHTTPSession session, String encodedName)
            throws IOException, ResponseException, JSONException {
        long contentLength = contentLength(session);
        if (contentLength < 1 || contentLength > BackgroundVideoLibrary.MAX_VIDEO_BYTES) {
            return error(
                    Response.Status.BAD_REQUEST,
                    "Background video exceeds the 256 MiB limit");
        }
        String contentType = session.getHeaders().get("content-type");
        if (contentType == null
                || !contentType.toLowerCase(java.util.Locale.US).startsWith("video/mp4")) {
            return error(
                    Response.Status.UNSUPPORTED_MEDIA_TYPE,
                    "An MP4 video Content-Type is required");
        }
        try {
            BackgroundVideoLibrary.StoreResult stored = backgroundVideos.store(
                    encodedName,
                    session.getInputStream(),
                    contentLength);
            boolean posterAvailable = backgroundVideos.poster(stored.video.id) != null;
            return response(
                    stored.duplicate ? Response.Status.OK : Response.Status.CREATED,
                    new JSONObject()
                            .put(
                                    "video",
                                    stored.video.toJson(false, false, posterAvailable))
                            .put("duplicate", stored.duplicate));
        } catch (IOException error) {
            return error(Response.Status.BAD_REQUEST, error.getMessage());
        }
    }

    private Response activateBackgroundVideo(String id) throws JSONException {
        try {
            if (!backgroundVideos.activate(id)) {
                return error(Response.Status.NOT_FOUND, "Background video not found");
            }
            configStore.setDashboardLayout(
                    configStore.getDashboardLayout().withBackgroundMode("video"));
            configStore.setDashboardUrl("");
            notifyConfigurationChanged();
            return response(Response.Status.OK, backgroundVideos.document());
        } catch (IOException | IllegalArgumentException error) {
            return error(Response.Status.CONFLICT, error.getMessage());
        }
    }

    private Response rollbackBackgroundVideo() throws JSONException {
        try {
            if (!backgroundVideos.rollback()) {
                return error(
                        Response.Status.CONFLICT,
                        "No previous background video is available");
            }
            configStore.setDashboardLayout(
                    configStore.getDashboardLayout().withBackgroundMode("video"));
            configStore.setDashboardUrl("");
            notifyConfigurationChanged();
            return response(Response.Status.OK, backgroundVideos.document());
        } catch (IOException | IllegalArgumentException error) {
            return error(Response.Status.CONFLICT, error.getMessage());
        }
    }

    private Response updateBackgroundVideoSchedule(JSONObject body) throws JSONException {
        try {
            BackgroundVideoSchedule schedule = BackgroundVideoSchedule.parse(body);
            backgroundVideos.updateSchedule(schedule);
            if (schedule.isActive()) {
                configStore.setDashboardLayout(
                        configStore.getDashboardLayout().withBackgroundMode("video"));
                configStore.setDashboardUrl("");
            }
            notifyConfigurationChanged();
            return response(Response.Status.OK, backgroundVideos.document());
        } catch (IllegalArgumentException error) {
            return error(Response.Status.BAD_REQUEST, error.getMessage());
        } catch (IOException error) {
            return error(Response.Status.CONFLICT, error.getMessage());
        }
    }

    private Response resumeBackgroundVideoSchedule() throws JSONException {
        try {
            backgroundVideos.resumeSchedule();
            notifyConfigurationChanged();
            return response(Response.Status.OK, backgroundVideos.document());
        } catch (IOException error) {
            return error(Response.Status.CONFLICT, error.getMessage());
        }
    }

    private Response deleteBackgroundVideo(String id) throws JSONException {
        try {
            BackgroundVideoLibrary.DeleteResult result = backgroundVideos.delete(id);
            switch (result) {
                case ACTIVE:
                    return error(
                            Response.Status.CONFLICT,
                            "Activate another background before deleting this one");
                case SCHEDULED:
                    return error(
                            Response.Status.CONFLICT,
                            "Remove this video from the schedule before deleting it");
                case NOT_FOUND:
                    return error(Response.Status.NOT_FOUND, "Background video not found");
                default:
                    notifyConfigurationChanged();
                    return response(
                            Response.Status.OK,
                            new JSONObject().put("deleted", true).put("id", id));
            }
        } catch (IOException error) {
            return error(Response.Status.CONFLICT, error.getMessage());
        }
    }

    private Response serveBackgroundVideoPoster(String id) {
        File poster = backgroundVideos.poster(id);
        if (poster == null) {
            return error(Response.Status.NOT_FOUND, "Background video poster not found");
        }
        try {
            Response result = newFixedLengthResponse(
                    Response.Status.OK,
                    "image/jpeg",
                    new FileInputStream(poster),
                    poster.length());
            result.addHeader("Cache-Control", "private, max-age=86400");
            result.addHeader("X-Content-Type-Options", "nosniff");
            return result;
        } catch (IOException error) {
            return error(Response.Status.NOT_FOUND, "Background video poster not found");
        }
    }

    private Response servePhoto(String encodedName) throws IOException {
        File photo = photos.resolve(encodedName);
        if (photo == null || !photo.isFile()) {
            return error(Response.Status.NOT_FOUND, "Photo not found");
        }
        Response result = newFixedLengthResponse(
                Response.Status.OK,
                PhotoLibrary.mimeType(photo.getName()),
                new FileInputStream(photo),
                photo.length());
        result.addHeader("Cache-Control", "private, max-age=3600");
        result.addHeader("X-Content-Type-Options", "nosniff");
        return result;
    }

    private Response serveScaledPhoto(String encodedName, int edge) {
        File variant;
        try {
            variant = photos.scaled(encodedName, edge);
        } catch (IOException error) {
            return error(Response.Status.UNSUPPORTED_MEDIA_TYPE, "Photo could not be decoded");
        }
        if (variant == null) {
            return error(Response.Status.NOT_FOUND, "Photo not found");
        }
        Response result;
        try {
            result = newFixedLengthResponse(
                    Response.Status.OK,
                    "image/jpeg",
                    new FileInputStream(variant),
                    variant.length());
        } catch (IOException error) {
            return error(Response.Status.NOT_FOUND, "Photo not found");
        }
        result.addHeader("Cache-Control", "private, max-age=86400");
        result.addHeader("X-Content-Type-Options", "nosniff");
        return result;
    }

    private static boolean isLoopback(IHTTPSession session) {
        String address = session.getRemoteIpAddress();
        return "127.0.0.1".equals(address)
                || "0:0:0:0:0:0:0:1".equals(address)
                || "::1".equals(address);
    }

    private Response updateBrightness(JSONObject body) throws JSONException {
        int value = body.optInt("value", -1);
        if (value < 1 || value > 255) {
            return error(Response.Status.BAD_REQUEST, "Brightness must be between 1 and 255");
        }
        boolean changed = automation.setDisplayBrightness(value);
        return response(
                changed ? Response.Status.OK : Response.Status.SERVICE_UNAVAILABLE,
                new JSONObject().put("changed", changed).put("value", value));
    }

    private Response updateVoice(JSONObject body) throws JSONException {
        if (!body.has("enabled") && !body.has("wakePhrase")) {
            return error(Response.Status.BAD_REQUEST, "Give enabled or wakePhrase");
        }
        if (body.has("enabled") && !(body.opt("enabled") instanceof Boolean)) {
            return error(Response.Status.BAD_REQUEST, "enabled must be true or false");
        }
        if (body.has("wakePhrase") && !(body.opt("wakePhrase") instanceof String)) {
            return error(Response.Status.BAD_REQUEST, "wakePhrase must be text; empty follows the mascot");
        }
        try {
            String phrase = body.has("wakePhrase") ? body.getString("wakePhrase").trim() : null;
            if (phrase != null && !phrase.isEmpty()) {
                phrase = WakePhrase.normalize(phrase);
            }
            if (phrase != null) {
                voice.setWakePhrase(phrase);
            }
            if (body.has("enabled")) {
                voice.setEnabled(body.getBoolean("enabled"));
            }
        } catch (IllegalArgumentException refused) {
            return error(Response.Status.BAD_REQUEST, refused.getMessage());
        }
        return response(Response.Status.OK, voice.snapshot());
    }

    private Response updateAssistant(JSONObject body) throws JSONException {
        for (String name : new String[]{"address", "key"}) {
            if (body.has(name) && !(body.opt(name) instanceof String)) {
                return error(Response.Status.BAD_REQUEST, name + " must be text");
            }
        }
        if (body.has("enabled") && !(body.opt("enabled") instanceof Boolean)) {
            return error(Response.Status.BAD_REQUEST, "enabled must be true or false");
        }
        if (body.has("mascot") && !(body.opt("mascot") instanceof String)) {
            return error(Response.Status.BAD_REQUEST, "mascot must be text");
        }
        JSONObject place = body.optJSONObject("place");
        if (body.has("place") && place == null) {
            return error(Response.Status.BAD_REQUEST, "place must be an object with height, side or both");
        }
        for (String name : new String[]{"height", "side"}) {
            if (place != null && place.has(name) && !(place.opt(name) instanceof String)) {
                return error(Response.Status.BAD_REQUEST, "place." + name + " must be text");
            }
        }
        try {
            // Worked out before anything is changed, so that a request is taken whole or not at all.
            PanelPlace wanted = place == null ? null : configStore.getPanelPlace().with(
                    place.has("height") ? place.getString("height") : null,
                    place.has("side") ? place.getString("side") : null);
            if (body.has("mascot")) {
                assistant.chooseMascot(body.getString("mascot"));
            }
            if (wanted != null) {
                assistant.choosePlace(wanted);
            }
            if (!body.has("enabled") && !body.has("address") && !body.has("key")) {
                // Choosing a character or a place is no reason to look for the companion afresh.
                return response(Response.Status.OK, assistant.snapshot());
            }
            assistant.configure(
                    body.has("enabled") ? body.getBoolean("enabled") : null,
                    body.has("address") ? body.getString("address") : null,
                    body.has("key") ? body.getString("key") : null);
        } catch (IllegalArgumentException refused) {
            return error(Response.Status.BAD_REQUEST, refused.getMessage());
        }
        return response(Response.Status.OK, assistant.snapshot());
    }

    /** A line on the glass from the companion; see docs/assistant.md. */
    private Response assistantSay(JSONObject body) throws JSONException {
        Object text = body.opt("text");
        if (!(text instanceof String)
                || ((String) text).trim().isEmpty()
                || ((String) text).length() > AssistantReply.MAX_TEXT
                || ((String) text).contains("\n")
                || ((String) text).contains("\r")) {
            return error(
                    Response.Status.BAD_REQUEST,
                    "text must be one line of 1 to " + AssistantReply.MAX_TEXT + " characters");
        }
        String kind = body.optString("kind", AssistantManager.KIND_REPLY);
        if (!AssistantManager.KIND_REPLY.equals(kind)
                && !AssistantManager.KIND_HEARD.equals(kind)
                && !AssistantManager.KIND_NOTICE.equals(kind)) {
            return error(Response.Status.BAD_REQUEST, "kind must be heard, reply or notice");
        }
        double seconds = body.optDouble("seconds", 0);
        if (body.has("seconds") && !(seconds >= 2 && seconds <= 30)) {
            return error(Response.Status.BAD_REQUEST, "seconds must be between 2 and 30");
        }
        java.util.List<GlassCaption.Row> details;
        try {
            if (body.has("details") && !(body.opt("details") instanceof JSONArray)) {
                throw new IllegalArgumentException("details must be a list of rows");
            }
            details = GlassCaption.rows(body.optJSONArray("details"), true);
        } catch (IllegalArgumentException refused) {
            return error(Response.Status.BAD_REQUEST, refused.getMessage());
        }
        boolean shown = assistant.say(((String) text).trim(), kind, Math.round(seconds * 1000), details);
        JSONObject result = new JSONObject().put("shown", shown);
        if (!shown) {
            result.put("reason", "sleeping");
        }
        return response(Response.Status.OK, result);
    }

    /** A request typed in the controls, passed on to the companion. */
    private Response assistantAsk(JSONObject body) throws JSONException {
        Object text = body.opt("text");
        if (!(text instanceof String)
                || ((String) text).trim().isEmpty()
                || ((String) text).length() > 500) {
            return error(Response.Status.BAD_REQUEST, "text must be 1 to 500 characters");
        }
        try {
            return response(Response.Status.OK, assistant.ask(((String) text).trim()));
        } catch (IOException unanswered) {
            return error(Response.Status.SERVICE_UNAVAILABLE, unanswered.getMessage());
        }
    }

    private Response screenshot(IHTTPSession session) throws IOException {
        java.util.List<String> asked = session.getParameters().get("width");
        byte[] picture = ScreenCapture.jpeg(
                ScreenCapture.width(asked == null || asked.isEmpty() ? null : asked.get(0)));
        if (picture == null) {
            return error(
                    Response.Status.CONFLICT,
                    "The glass shows nothing now: the display is dark or the dashboard is not in front");
        }
        Response result = newFixedLengthResponse(
                Response.Status.OK, "image/jpeg", new ByteArrayInputStream(picture), picture.length);
        result.addHeader("Cache-Control", "no-store");
        result.addHeader("X-Content-Type-Options", "nosniff");
        return result;
    }

    private Response uploadVoiceModel(IHTTPSession session)
            throws IOException, ResponseException, JSONException {
        long contentLength = contentLength(session);
        if (contentLength < 1 || contentLength > VoiceModelArchive.MAX_ARCHIVE_BYTES) {
            return error(Response.Status.BAD_REQUEST, "A speech model archive is at most 96 MB");
        }
        String contentType = session.getHeaders().get("content-type");
        if (contentType == null
                || !contentType.toLowerCase(java.util.Locale.US).startsWith("application/zip")) {
            return error(Response.Status.UNSUPPORTED_MEDIA_TYPE, "A zip Content-Type is required");
        }
        File cache = context.getCacheDir();
        // Room for the archive and for what it unpacks to: seldom more than twice its size.
        long unpacked = Math.min(VoiceModelArchive.MAX_UNPACKED_BYTES, contentLength * 4);
        if (cache.getUsableSpace() < contentLength + unpacked) {
            return error(Response.Status.CONFLICT, "Not enough free storage for a speech model");
        }
        File upload = File.createTempFile("voice-model", ".zip", cache);
        try {
            String sha256 = receive(session.getInputStream(), contentLength, upload);
            String expected = session.getHeaders().get("x-content-sha256");
            if (expected != null && !expected.trim().equalsIgnoreCase(sha256)) {
                return error(Response.Status.BAD_REQUEST, "The upload does not match its SHA-256");
            }
            try {
                voice.installModel(upload, sha256);
            } catch (IOException refused) {
                return error(Response.Status.BAD_REQUEST, refused.getMessage());
            }
            return response(Response.Status.CREATED, voice.snapshot());
        } finally {
            upload.delete();
        }
    }

    private Response hearVoiceClip(IHTTPSession session)
            throws IOException, ResponseException, JSONException {
        long contentLength = contentLength(session);
        if (contentLength < 1 || contentLength > 8L * 1024 * 1024) {
            return error(Response.Status.BAD_REQUEST, "A clip is at most 8 MB");
        }
        File clip = File.createTempFile("voice-clip", ".wav", context.getCacheDir());
        receive(session.getInputStream(), contentLength, clip);
        try {
            // The recogniser's process deletes the clip once it has read it.
            voice.injectClip(clip);
        } catch (IOException notListening) {
            clip.delete();
            return error(Response.Status.CONFLICT, notListening.getMessage());
        }
        return response(Response.Status.ACCEPTED, new JSONObject().put("accepted", true));
    }

    /** Writes exactly {@code length} bytes of a request body to a file; returns their SHA-256. */
    private static String receive(InputStream input, long length, File target) throws IOException {
        MessageDigest digest;
        try {
            digest = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException impossible) {
            throw new IOException(impossible);
        }
        byte[] buffer = new byte[64 * 1024];
        long remaining = length;
        try (OutputStream output = new FileOutputStream(target)) {
            while (remaining > 0) {
                int count = input.read(buffer, 0, (int) Math.min(buffer.length, remaining));
                if (count < 0) {
                    throw new IOException("The upload ended early");
                }
                output.write(buffer, 0, count);
                digest.update(buffer, 0, count);
                remaining -= count;
            }
        }
        StringBuilder hex = new StringBuilder();
        for (byte value : digest.digest()) {
            hex.append(String.format(java.util.Locale.ROOT, "%02x", value));
        }
        return hex.toString();
    }

    private Response updateName(JSONObject body) throws JSONException {
        String name = body.optString("name", null);
        if (name == null || name.trim().isEmpty() || name.length() > 64) {
            return error(Response.Status.BAD_REQUEST, "Name must contain 1-64 characters");
        }
        String keptBy = controls.setName(name);
        configStore.setDisplayName(name);
        return response(
                Response.Status.OK,
                new JSONObject().put("changed", true).put("name", name).put("keptBy", keptBy));
    }

    private Response systemStatus() throws JSONException {
        systemHelper.connect();
        JSONObject capabilities = systemHelper.capabilities();
        JSONObject result = new JSONObject();
        result.put("connected", systemHelper.isConnected());
        result.put("capabilities", capabilities == null ? JSONObject.NULL : capabilities);
        return response(Response.Status.OK, result);
    }

    private Response prepareKiosk() throws JSONException {
        systemHelper.connect();
        boolean prepared = systemHelper.prepareKiosk();
        return response(
                prepared ? Response.Status.OK : Response.Status.SERVICE_UNAVAILABLE,
                new JSONObject().put("prepared", prepared));
    }

    private Response setHome(JSONObject body) throws JSONException {
        systemHelper.connect();
        boolean enabled = body.optBoolean("enabled", true);
        boolean changed = systemHelper.setMirrorHome(enabled);
        return response(
                changed ? Response.Status.OK : Response.Status.SERVICE_UNAVAILABLE,
                new JSONObject().put("changed", changed).put("enabled", enabled));
    }

    private Response playMedia(JSONObject body) throws JSONException {
        if (automation.isSleeping()) {
            return error(Response.Status.CONFLICT, "Mirror is sleeping");
        }
        String url = body.optString("url", null);
        if (!InputValidator.validMediaUrl(url)) {
            return error(
                    Response.Status.BAD_REQUEST,
                    "Media URL must use HTTP, HTTPS, or RTSP");
        }
        MediaPlaybackManager.PlayRequest request = new MediaPlaybackManager.PlayRequest(
                url,
                body.optString("mimeType", null),
                body.optString("title", null),
                parseRequestHeaders(body.optJSONObject("headers")),
                InputValidator.playbackNumber(body, "time", 0),
                InputValidator.playbackNumber(body, "volume", 1),
                InputValidator.playbackNumber(body, "speed", 1));
        boolean accepted = media.play(request);
        return response(
                accepted ? Response.Status.ACCEPTED : Response.Status.BAD_REQUEST,
                new JSONObject().put("accepted", accepted));
    }

    private Response seekMedia(JSONObject body) throws JSONException {
        double seconds = body.optDouble("time", Double.NaN);
        if (Double.isNaN(seconds) || seconds < 0) {
            return error(Response.Status.BAD_REQUEST, "Seek time must be non-negative");
        }
        media.seek(seconds);
        return response(Response.Status.ACCEPTED, new JSONObject().put("time", seconds));
    }

    private Response updateSound(JSONObject body) throws JSONException {
        try {
            return response(Response.Status.OK, sound.update(body));
        } catch (IllegalArgumentException refused) {
            return error(Response.Status.BAD_REQUEST, refused.getMessage());
        }
    }

    private Response setMediaVolume(JSONObject body) throws JSONException {
        double volume = body.optDouble("volume", Double.NaN);
        if (Double.isNaN(volume) || volume < 0 || volume > 1) {
            return error(Response.Status.BAD_REQUEST, "Volume must be between 0 and 1");
        }
        media.setVolume(volume);
        return response(Response.Status.ACCEPTED, new JSONObject().put("volume", volume));
    }

    static Map<String, String> parseRequestHeaders(JSONObject headers)
            throws JSONException {
        Map<String, String> result = new HashMap<>();
        if (headers == null) {
            return result;
        }
        if (headers.length() > 1) {
            throw new JSONException("Only the companion media header is supported");
        }
        int totalLength = 0;
        Iterator<String> names = headers.keys();
        while (names.hasNext()) {
            String name = names.next();
            String value = headers.getString(name);
            String lowerName = name.toLowerCase(java.util.Locale.US);
            if (!"x-companion-token".equals(lowerName)
            || value.isEmpty()
            || value.length() > 256
            || value.contains("\r")
            || value.contains("\n")) {
        throw new JSONException("Invalid media request header");
            }
            totalLength += name.length() + value.length();
            if (totalLength > 8192) {
        throw new JSONException("Media request headers are too large");
            }
            result.put(name, value);
        }
        return result;
    }

    private JSONObject readJson(IHTTPSession session)
            throws IOException, ResponseException, JSONException {
        String lengthValue = session.getHeaders().get("content-length");
        if (lengthValue == null) {
            throw new ResponseException(
                    Response.Status.BAD_REQUEST,
                    "Content-Length is required");
        }
        int length;
        try {
            length = Integer.parseInt(lengthValue);
        } catch (NumberFormatException error) {
            throw new ResponseException(
                    Response.Status.BAD_REQUEST,
                    "Invalid Content-Length header");
        }
        if (length < 0 || length > MAX_BODY_BYTES) {
            throw new ResponseException(
                    Response.Status.BAD_REQUEST,
                    "Request body is too large");
        }
        // Not NanoHTTPD's parseBody: it reads a POST as ASCII; see RequestText.
        String body = RequestText.read(session.getInputStream(), length);
        return body.trim().isEmpty() ? new JSONObject() : new JSONObject(body);
    }

    private static long contentLength(IHTTPSession session) throws ResponseException {
        String value = session.getHeaders().get("content-length");
        if (value == null) {
            throw new ResponseException(
                    Response.Status.LENGTH_REQUIRED,
                    "Content-Length is required");
        }
        try {
            return Long.parseLong(value);
        } catch (NumberFormatException error) {
            throw new ResponseException(
                    Response.Status.BAD_REQUEST,
                    "Invalid Content-Length header");
        }
    }

    private boolean authorized(IHTTPSession session) {
        return pairing.authenticate(bearerToken(session));
    }

    private static String bearerToken(IHTTPSession session) {
        String authorization = session.getHeaders().get("authorization");
        return authorization != null && authorization.startsWith("Bearer ")
                ? authorization.substring("Bearer ".length())
                : null;
    }

    private Response controlAsset(String uri) throws IOException {
        String assetName;
        String mimeType;
        boolean document = false;
        switch (uri) {
            case "/":
            case "/index.html":
                assetName = "control/index.html";
                mimeType = "text/html; charset=utf-8";
                document = true;
                break;
            case "/app.js":
                assetName = "control/app.js";
                mimeType = "application/javascript; charset=utf-8";
                break;
            case "/clock.js":
                assetName = "control/clock.js";
                mimeType = "application/javascript; charset=utf-8";
                break;
            case "/styles.css":
                assetName = "control/styles.css";
                mimeType = "text/css; charset=utf-8";
                break;
            case "/manifest.webmanifest":
                assetName = "control/manifest.webmanifest";
                mimeType = "application/manifest+json; charset=utf-8";
                break;
            case "/icon.svg":
                assetName = "control/icon.svg";
                mimeType = "image/svg+xml";
                break;
            case "/dashboard/mirror.css":
                assetName = "control/dashboard/mirror.css";
                mimeType = "text/css; charset=utf-8";
                break;
            case "/dashboard/mirror.js":
                assetName = "control/dashboard/mirror.js";
                mimeType = "application/javascript; charset=utf-8";
                break;
            case "/dashboard/offline.html":
                assetName = "control/dashboard/offline.html";
                mimeType = "text/html; charset=utf-8";
                document = true;
                break;
            case "/dashboard/offline.css":
                assetName = "control/dashboard/offline.css";
                mimeType = "text/css; charset=utf-8";
                break;
            case "/dashboard/offline.js":
                assetName = "control/dashboard/offline.js";
                mimeType = "application/javascript; charset=utf-8";
                break;
            case "/dashboard/custom.html":
                assetName = "control/dashboard/custom.html";
                mimeType = "text/html; charset=utf-8";
                document = true;
                break;
            case "/dashboard/custom.css":
                assetName = "control/dashboard/custom.css";
                mimeType = "text/css; charset=utf-8";
                break;
            case "/dashboard/custom.js":
                assetName = "control/dashboard/custom.js";
                mimeType = "application/javascript; charset=utf-8";
                break;
            default:
                return null;
        }

        byte[] contents;
        try (InputStream input = context.getAssets().open(assetName);
                ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int count;
            while ((count = input.read(buffer)) != -1) {
                output.write(buffer, 0, count);
            }
            contents = output.toByteArray();
        }
        Response result = newFixedLengthResponse(
                Response.Status.OK,
                mimeType,
                new ByteArrayInputStream(contents),
                contents.length);
        result.addHeader("Cache-Control", document ? "no-store" : "no-cache");
        result.addHeader(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                        + "img-src 'self' data: blob:; connect-src 'self'; "
                        + "frame-ancestors 'none'; base-uri 'none'; form-action 'self'");
        result.addHeader("X-Content-Type-Options", "nosniff");
        result.addHeader("X-Frame-Options", "DENY");
        result.addHeader("Referrer-Policy", "no-referrer");
        return result;
    }

    private void notifyConfigurationChanged() {
        Intent intent = new Intent(ControlServerService.ACTION_CONFIGURATION_CHANGED);
        intent.setPackage(context.getPackageName());
        context.sendBroadcast(intent);
    }

    private static Response error(Response.Status status, String message) {
        try {
            return response(status, new JSONObject().put("error", message));
        } catch (JSONException impossible) {
            return newFixedLengthResponse(status, MIME_PLAINTEXT, message);
        }
    }

    private static Response response(Response.Status status, JSONObject body) {
        Response response = newFixedLengthResponse(
                status,
                "application/json; charset=utf-8",
                body.toString());
        response.addHeader("Cache-Control", "no-store");
        return response;
    }
}
