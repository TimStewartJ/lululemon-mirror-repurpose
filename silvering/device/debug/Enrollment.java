package dev.mirror.silvering.debug;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.Uri;
import android.os.Binder;
import android.os.Bundle;
import android.os.SystemProperties;
import android.provider.Settings;
import android.util.Base64;

import com.android.org.bouncycastle.x509.X509V3CertificateGenerator;

import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.math.BigInteger;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.cert.CertificateException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.security.spec.PKCS8EncodedKeySpec;
import java.util.Date;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;
import javax.security.auth.x500.X500Principal;

public final class Enrollment extends ContentProvider {
    static SharedPreferences store(Context context) {
        return context.getSharedPreferences("owner-v1", Context.MODE_PRIVATE);
    }

    static boolean debugEnabled(Context context) {
        return SystemProperties.getBoolean("ro.adb.secure", false)
                && Settings.Global.getInt(context.getContentResolver(), "adb_enabled", 0) == 1;
    }

    static String digest(byte[] value) throws GeneralSecurityException {
        byte[] hash = MessageDigest.getInstance("SHA-256").digest(value);
        return String.format("%064x", new BigInteger(1, hash));
    }

    // Android's shell cannot read adb_keys directly. The API 23 USB service supplies
    // the current *public* keys in its DUMP interface; never include them in logs.
    static byte[] trustedKey(String pin) throws IOException, GeneralSecurityException {
        Process dump = new ProcessBuilder("/system/bin/dumpsys", "usb").start();
        try (BufferedReader lines = new BufferedReader(new InputStreamReader(dump.getInputStream()))) {
            int section = 0;
            byte[] found = null;
            String line;
            while ((line = lines.readLine()) != null) {
                line = line.trim();
                if (line.equals("USB Debugging State:")) section = 1;
                else if (section == 1 && line.equals("User keys:")) section = 2;
                else if (section == 2 && line.equals("System keys:")) section = 3;
                else if (section == 2) {
                    String encoded = line.split("\\s+", 2)[0];
                    if (!encoded.matches("[A-Za-z0-9+/]{699}=")) continue;
                    byte[] key = Base64.decode(encoded, Base64.NO_WRAP);
                    if (pin.equals(digest(key))) found = key;
                }
            }
            if (section != 3 || found == null) throw new IOException("ADB key not trusted by Android");
            return found;
        } finally {
            dump.destroy();
        }
    }

    @Override public boolean onCreate() { return true; }

    @Override public synchronized Bundle call(String method, String argument, Bundle extras) {
        if (Binder.getCallingUid() != 2000) throw new SecurityException("Requires shell");
        Context context = getContext();
        SharedPreferences state = store(context);
        Bundle reply = new Bundle();
        try {
            if ("revoke".equals(method)) {
                if (!state.edit().clear().commit()) throw new IOException("Revocation not saved");
                context.stopService(new Intent(context, Broker.class));
                reply.putString("reply", "off");
            } else if ("enroll".equals(method)) {
                Intent usb = context.registerReceiver(null,
                        new IntentFilter("android.hardware.usb.action.USB_STATE"));
                if (!debugEnabled(context) || usb == null || !usb.getBooleanExtra("configured", false)
                        || !usb.getBooleanExtra("adb", false)) {
                    throw new SecurityException("Requires a configured secure USB debugging connection");
                }
                if (argument == null || !argument.matches("[a-f0-9]{64}\\.[a-f0-9]{64}")) {
                    throw new IllegalArgumentException("Expected TLS and ADB public key pins");
                }
                trustedKey(argument.substring(65));
                if (state.contains("owner")) {
                    if (!argument.equals(state.getString("owner", null))) {
                        throw new SecurityException("Another owner enrolled; revoke first");
                    }
                } else {
                    saveIdentity(state, argument);
                }
                context.startService(new Intent(context, Broker.class));
                reply.putString("reply", state.getString("certificate", null));
            } else {
                throw new IllegalArgumentException("Unknown operation");
            }
        } catch (IOException | GeneralSecurityException e) {
            throw new IllegalStateException(e.getMessage(), e);
        }
        return reply;
    }

    @SuppressWarnings("deprecation")
    private static void saveIdentity(SharedPreferences state, String owner)
            throws GeneralSecurityException, IOException {
        KeyPairGenerator gen = KeyPairGenerator.getInstance("EC");
        gen.initialize(256);
        KeyPair pair = gen.generateKeyPair();
        // Do not depend on a vendor keymaster or the unit having set its clock yet.
        X509V3CertificateGenerator cert = new X509V3CertificateGenerator();
        X500Principal name = new X500Principal("CN=Silvering");
        cert.setSubjectDN(name);
        cert.setIssuerDN(name);
        cert.setSerialNumber(BigInteger.ONE);
        cert.setNotBefore(new Date(0));
        cert.setNotAfter(new Date(4102444800000L));
        cert.setPublicKey(pair.getPublic());
        cert.setSignatureAlgorithm("SHA256withECDSA");
        byte[] der = cert.generate(pair.getPrivate()).getEncoded();
        if (!state.edit().putString("owner", owner)
                .putString("certificate", Base64.encodeToString(der, Base64.NO_WRAP))
                .putString("private", Base64.encodeToString(pair.getPrivate().getEncoded(), Base64.NO_WRAP))
                .commit()) {
            state.edit().clear().commit();
            throw new IOException("Enrollment not saved");
        }
    }

    static SSLContext tls(SharedPreferences state, final String clientPin)
            throws GeneralSecurityException, IOException {
        byte[] der = Base64.decode(state.getString("certificate", ""), Base64.NO_WRAP);
        X509Certificate cert = (X509Certificate) CertificateFactory.getInstance("X.509")
                .generateCertificate(new ByteArrayInputStream(der));
        PrivateKey key = KeyFactory.getInstance("EC").generatePrivate(new PKCS8EncodedKeySpec(
                Base64.decode(state.getString("private", ""), Base64.NO_WRAP)));
        KeyStore keys = KeyStore.getInstance("BKS");
        keys.load(null, null);
        keys.setKeyEntry("device", key, new char[0], new X509Certificate[] {cert});
        KeyManagerFactory km = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        km.init(keys, new char[0]);
        X509TrustManager trust = new X509TrustManager() {
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
            public void checkServerTrusted(X509Certificate[] chain, String auth) throws CertificateException {
                throw new CertificateException("Server only");
            }
            public void checkClientTrusted(X509Certificate[] chain, String auth) throws CertificateException {
                try {
                    if (chain.length == 1 && clientPin.equals(digest(chain[0].getEncoded()))) return;
                } catch (GeneralSecurityException e) {
                    throw new CertificateException(e);
                }
                throw new CertificateException("Unrecognized computer");
            }
        };
        SSLContext tls = SSLContext.getInstance("TLSv1.2");
        tls.init(km.getKeyManagers(), new TrustManager[] {trust}, null);
        return tls;
    }

    @Override public String getType(Uri uri) { return null; }
    @Override public Cursor query(Uri u, String[] p, String s, String[] a, String o) { throw new UnsupportedOperationException(); }
    @Override public Uri insert(Uri u, ContentValues v) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri u, String s, String[] a) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri u, ContentValues v, String s, String[] a) { throw new UnsupportedOperationException(); }
}
