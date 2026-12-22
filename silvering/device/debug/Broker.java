package dev.mirror.silvering.debug;

import android.app.Notification;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.IBinder;
import android.os.SystemClock;
import android.util.Log;

import java.io.DataInputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.security.GeneralSecurityException;
import java.util.Collections;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;

public final class Broker extends Service {
    private static final String TAG = "SilveringDebug";
    private static final File SESSIOND = new File("/dev/socket/silvering-sessiond");
    private Thread listener;

    public static final class Boot extends BroadcastReceiver {
        @Override public void onReceive(Context context, Intent intent) {
            if (Enrollment.store(context).contains("owner")) {
                context.startService(new Intent(context, Broker.class));
            }
        }
    }

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (!Enrollment.store(this).contains("owner")) {
            stopSelf(startId);
            return START_NOT_STICKY;
        }
        startForeground(1, new Notification.Builder(this)
                .setSmallIcon(android.R.drawable.ic_lock_lock)
                .setContentTitle("Private Wi-Fi debugging enabled").build());
        if (listener == null) {
            listener = new Thread(new Runnable() {
                public void run() { listen(); }
            }, TAG);
            listener.start();
        }
        return START_STICKY;
    }

    @Override public void onDestroy() {
        if (listener != null) listener.interrupt();
        super.onDestroy();
    }

    private InetAddress address() throws IOException {
        if (!Enrollment.debugEnabled(this)) return null;
        NetworkInterface wifi = NetworkInterface.getByName(
                android.os.SystemProperties.get("wifi.interface", "wlan0"));
        if (wifi == null || !wifi.isUp()) return null;
        for (InetAddress ip : Collections.list(wifi.getInetAddresses())) {
            if (ip instanceof Inet4Address && ip.isSiteLocalAddress()) return ip;
        }
        return null;
    }

    private void listen() {
        SharedPreferences state = Enrollment.store(this);
        try {
            while (!Thread.currentThread().isInterrupted()) {
                String owner = state.getString("owner", "");
                if (!owner.matches("[a-f0-9]{64}\\.[a-f0-9]{64}")) return;
                try {
                    InetAddress ip = address();
                    if (ip != null) listenOn(ip, state, owner);
                } catch (IOException | GeneralSecurityException e) {
                    Log.w(TAG, "Cannot serve private debugging", e);
                }
                Thread.sleep(3000);
            }
        } catch (InterruptedException stop) {
            Thread.currentThread().interrupt();
        }
    }

    private void listenOn(InetAddress ip, SharedPreferences state, String owner)
            throws IOException, GeneralSecurityException, InterruptedException {
        String certificate = state.getString("certificate", "");
        SSLContext tls = Enrollment.tls(state, owner.substring(0, 64));
        try (ServerSocket server = new ServerSocket()) {
            server.setReuseAddress(true);
            server.bind(new InetSocketAddress(ip, 8792), 1);
            server.setSoTimeout(3000);
            while (!Thread.currentThread().isInterrupted() && ip.equals(address())
                    && owner.equals(state.getString("owner", ""))
                    && certificate.equals(state.getString("certificate", ""))) {
                try (Socket peer = server.accept()) {
                    if (!peer.getInetAddress().isSiteLocalAddress()) continue;
                    peer.setTcpNoDelay(true);
                    Session session = new Session(peer, tls, owner.substring(65));
                    session.start();
                    try {
                        long nextCheck = SystemClock.elapsedRealtime() + 10000;
                        while (session.isAlive() && ip.equals(address())
                                && certificate.equals(state.getString("certificate", ""))
                                && SystemClock.elapsedRealtime() < session.deadline) {
                            session.join(500);
                            if (SystemClock.elapsedRealtime() >= nextCheck) {
                                Enrollment.trustedKey(owner.substring(65));
                                nextCheck = SystemClock.elapsedRealtime() + 10000;
                            }
                        }
                    } finally {
                        session.end();
                    }
                } catch (SocketTimeoutException idle) {
                    // Re-check address, enrollment and Android debugging state.
                }
            }
        }
    }

    /** The debugging process, and the streams to talk to it. */
    private interface Worker {
        InputStream input() throws IOException;
        OutputStream output() throws IOException;
        void end();
    }

    /**
     * Images built with SILVERING_ENABLE_ROOT=1 have a root helper that starts the session, so
     * that su works in it (silvering-sessiond). Any other image starts it from this app.
     */
    private static Worker startWorker() throws IOException {
        if (SESSIOND.exists()) {
            final LocalSocket socket = new LocalSocket();
            try {
                socket.connect(new LocalSocketAddress(SESSIOND.getPath(),
                        LocalSocketAddress.Namespace.FILESYSTEM));
                if (socket.getPeerCredentials().getUid() != 0) throw new IOException("Not root's helper");
                return new Worker() {
                    public InputStream input() throws IOException { return socket.getInputStream(); }
                    public OutputStream output() throws IOException { return socket.getOutputStream(); }
                    public void end() {
                        // Closing alone does not wake a blocked read here. The helper kills the
                        // process when the connection ends.
                        try {
                            socket.shutdownInput();
                            socket.shutdownOutput();
                        } catch (IOException e) {
                            Log.i(TAG, "Session had ended");
                        }
                        try { socket.close(); } catch (IOException e) { Log.w(TAG, "Close failed", e); }
                    }
                };
            } catch (IOException e) {
                socket.close();
                Log.w(TAG, "Root helper unavailable; su will not work in this session", e);
            }
        }
        final Process process = new ProcessBuilder("/system/bin/silvering-session").start();
        return new Worker() {
            public InputStream input() { return process.getInputStream(); }
            public OutputStream output() { return process.getOutputStream(); }
            public void end() { process.destroy(); }
        };
    }

    private static final class Session extends Thread {
        final Socket peer;
        final SSLContext tls;
        final String keyPin;
        volatile long deadline = SystemClock.elapsedRealtime() + 10000;
        private Worker worker;

        Session(Socket peer, SSLContext tls, String keyPin) {
            this.peer = peer;
            this.tls = tls;
            this.keyPin = keyPin;
        }

        synchronized void end() {
            try { peer.close(); } catch (IOException e) { Log.w(TAG, "Close failed", e); }
            if (worker != null) worker.end();
            worker = null;
        }

        @Override public void run() {
            try (SSLSocket secure = (SSLSocket) tls.getSocketFactory().createSocket(peer,
                    peer.getInetAddress().getHostAddress(), peer.getPort(), false)) {
                secure.setUseClientMode(false);
                secure.setEnabledProtocols(new String[] {"TLSv1.2"});
                secure.setEnabledCipherSuites(new String[] {"TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256"});
                secure.setNeedClientAuth(true);
                secure.startHandshake();
                DataInputStream fromHost = new DataInputStream(secure.getInputStream());
                final OutputStream toHost = secure.getOutputStream();
                if (fromHost.readInt() != 0x53444231) throw new IOException("Expected SDB1");
                int seconds = fromHost.readUnsignedShort();
                if (seconds < 5 || seconds > 900) throw new IOException("Invalid lifetime");
                byte[] key = Enrollment.trustedKey(keyPin);
                // Starting it may block, so end() must not have to wait for that.
                Worker started = startWorker();
                synchronized (this) {
                    if (peer.isClosed() || SystemClock.elapsedRealtime() >= deadline) {
                        started.end();
                        return;
                    }
                    deadline = SystemClock.elapsedRealtime() + seconds * 1000L;
                    worker = started;
                }
                final InputStream output = started.input();
                OutputStream input = started.output();
                input.write(key);
                input.flush();
                toHost.write(1);
                toHost.flush();
                new Thread(new Runnable() {
                    public void run() { relay(output, toHost); }
                }).start();
                relay(fromHost, input);
            } catch (IOException | GeneralSecurityException e) {
                Log.w(TAG, "Debug session refused: " + e.getClass().getSimpleName());
            } finally {
                end();
            }
        }

        private void relay(InputStream in, OutputStream out) {
            try {
                byte[] buffer = new byte[16384];
                int n;
                while ((n = in.read(buffer)) != -1) {
                    out.write(buffer, 0, n);
                    out.flush();
                }
            } catch (IOException e) {
                Log.i(TAG, "Debug stream closed");
            } finally {
                end();
            }
        }
    }
}
