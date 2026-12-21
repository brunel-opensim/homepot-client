package com.homepot.agent;

import android.app.ActivityManager;
import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.TrafficStats;
import android.os.Process;
import android.os.StatFs;
import android.os.SystemClock;
import android.util.Log;
import java.io.BufferedReader;
import java.io.FileReader;
import java.io.IOException;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Collects Android system metrics through public platform APIs.
 *
 * <p>Python's psutil cannot read several {@code /proc} and {@code sysfs}
 * files from an Android app sandbox. This collector supplies the core
 * telemetry values the Dashboard needs: CPU usage from {@code /proc/stat}
 * deltas, memory from {@link ActivityManager.MemoryInfo}, storage usage from a
 * {@link StatFs} on the app data partition, and uptime from
 * {@link SystemClock#elapsedRealtime()}.
 */
final class SystemMetricsCollector {

    private static final String TAG = "HomepotSystemMetrics";
    private static final String PROC_STAT = "/proc/stat";
    private static final long CPU_SAMPLE_INTERVAL_MS = 100L;
    private static final Object CPU_LOCK = new Object();
    private static final Object NETWORK_LOCK = new Object();

    /** Cached [totalTicks, idleTicks] from the previous CPU sample. */
    private static long[] lastCpuTimes;

    /** Cached [cpuMillis, wallMillis] for the process-CPU fallback. */
    private static long[] lastProcessCpuSample;

    /** Cached [rxBytes, txBytes, wallMillis] for network throughput. */
    private static long[] lastNetworkSample;

    /** Once /proc/stat is denied, skip it on later cycles to avoid log spam. */
    private static boolean procStatUnavailable;

    private SystemMetricsCollector() {}

    /** Collect the native system metrics payload. */
    static JSONObject collect(Context context) throws JSONException {
        JSONObject result = new JSONObject();
        Long uptime = readUptimeSeconds();
        result.put(
            "uptime_seconds",
            uptime == null ? JSONObject.NULL : uptime
        );
        Double cpu = readCpuUsagePercent();
        result.put("cpu_usage", cpu == null ? JSONObject.NULL : cpu);
        Double memory = readMemoryUsagePercent(context);
        result.put("memory_usage", memory == null ? JSONObject.NULL : memory);
        Double disk = readDiskUsagePercent(context);
        result.put("disk_usage", disk == null ? JSONObject.NULL : disk);
        putNetworkMetrics(context, result);
        result.put("source", "android");
        return result;
    }

    /** Parse the aggregate {@code cpu} line from {@code /proc/stat}. */
    static long[] parseCpuTimes(String line) {
        if (line == null) {
            return null;
        }
        String trimmed = line.trim();
        if (
            !trimmed.startsWith("cpu ") && !trimmed.startsWith("cpu\t")
        ) {
            return null;
        }
        String[] parts = trimmed.split("\\s+");
        if (parts.length < 5) {
            return null;
        }
        int count = Math.min(parts.length - 1, 8);
        long[] values = new long[count];
        long total = 0L;
        for (int i = 0; i < count; i++) {
            try {
                values[i] = Long.parseLong(parts[i + 1]);
            } catch (NumberFormatException error) {
                return null;
            }
            total += values[i];
        }
        // Field order: user nice system idle iowait irq softirq steal.
        // guest/guest_nice are intentionally excluded because the kernel
        // already accounts for them in user/nice.
        long idle = values[3];
        if (count > 4) {
            idle += values[4];
        }
        return new long[] { total, idle };
    }

    /** Compute CPU utilization between two [/proc/stat] samples. */
    static Double computeCpuPercent(long[] previous, long[] current) {
        if (previous == null || current == null) {
            return null;
        }
        long totalDelta = current[0] - previous[0];
        long idleDelta = current[1] - previous[1];
        if (totalDelta <= 0L) {
            return null;
        }
        double percent =
            (100.0 * (double) (totalDelta - idleDelta)) / (double) totalDelta;
        if (percent < 0.0) {
            percent = 0.0;
        } else if (percent > 100.0) {
            percent = 100.0;
        }
        return round1(percent);
    }

    /** Compute app-process CPU utilization between two samples. */
    static Double computeProcessCpuPercent(
        long previousCpuMillis,
        long currentCpuMillis,
        long previousWallMillis,
        long currentWallMillis
    ) {
        long wallDelta = currentWallMillis - previousWallMillis;
        if (wallDelta <= 0L) {
            return null;
        }
        long cpuDelta = Math.max(0L, currentCpuMillis - previousCpuMillis);
        double percent = (100.0 * (double) cpuDelta) / (double) wallDelta;
        return round1(clampPercent(percent));
    }

    private static Double readCpuUsagePercent() {
        synchronized (CPU_LOCK) {
            if (!procStatUnavailable) {
                long[] current = readProcStatCpuTimes();
                if (current != null) {
                    if (lastCpuTimes == null) {
                        lastCpuTimes = current;
                        if (!sleepForSample()) {
                            return null;
                        }
                        current = readProcStatCpuTimes();
                        if (current == null) {
                            return readProcessCpuUsagePercent();
                        }
                    }
                    Double percent = computeCpuPercent(
                        lastCpuTimes,
                        current
                    );
                    lastCpuTimes = current;
                    if (percent != null) {
                        return percent;
                    }
                }
            }
            return readProcessCpuUsagePercent();
        }
    }

    private static Double readProcessCpuUsagePercent() {
        try {
            long cpuMillis = Process.getElapsedCpuTime();
            long wallMillis = SystemClock.elapsedRealtime();
            if (lastProcessCpuSample == null) {
                lastProcessCpuSample = new long[] {
                    cpuMillis,
                    wallMillis,
                };
                if (!sleepForSample()) {
                    return null;
                }
                cpuMillis = Process.getElapsedCpuTime();
                wallMillis = SystemClock.elapsedRealtime();
            }
            long[] previous = lastProcessCpuSample;
            lastProcessCpuSample = new long[] { cpuMillis, wallMillis };
            return computeProcessCpuPercent(
                previous[0],
                cpuMillis,
                previous[1],
                wallMillis
            );
        } catch (Throwable error) {
            Log.w(
                TAG,
                "Unable to read process CPU time: " + error.getMessage()
            );
            return null;
        }
    }

    private static boolean sleepForSample() {
        try {
            Thread.sleep(CPU_SAMPLE_INTERVAL_MS);
            return true;
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            return false;
        }
    }

    private static long[] readProcStatCpuTimes() {
        try (
            BufferedReader reader = new BufferedReader(
                new FileReader(PROC_STAT)
            )
        ) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.startsWith("cpu ")) {
                    return parseCpuTimes(line);
                }
            }
        } catch (IOException | SecurityException error) {
            procStatUnavailable = true;
            Log.w(
                TAG,
                "Unable to read /proc/stat; using process CPU fallback: " +
                error.getMessage()
            );
        }
        return null;
    }

    /** Compute download/upload bytes per second between two TrafficStats samples. */
    static double[] computeNetworkRates(
        long previousRx,
        long previousTx,
        long previousWallMillis,
        long currentRx,
        long currentTx,
        long currentWallMillis
    ) {
        long wallDelta = currentWallMillis - previousWallMillis;
        if (wallDelta <= 0L) {
            return null;
        }
        long rxDelta = Math.max(0L, currentRx - previousRx);
        long txDelta = Math.max(0L, currentTx - previousTx);
        double download = (1000.0 * (double) rxDelta) / (double) wallDelta;
        double upload = (1000.0 * (double) txDelta) / (double) wallDelta;
        return new double[] { round1(download), round1(upload) };
    }

    private static void putNetworkMetrics(
        Context context,
        JSONObject result
    ) throws JSONException {
        String connectionType = null;
        String interfaceName = null;
        try {
            if (context != null) {
                ConnectivityManager manager =
                    (ConnectivityManager) context.getSystemService(
                        Context.CONNECTIVITY_SERVICE
                    );
                if (manager != null) {
                    Network active = manager.getActiveNetwork();
                    if (active != null) {
                        NetworkCapabilities capabilities =
                            manager.getNetworkCapabilities(active);
                        if (capabilities != null) {
                            if (
                                capabilities.hasTransport(
                                    NetworkCapabilities.TRANSPORT_WIFI
                                )
                            ) {
                                connectionType = "wifi";
                            } else if (
                                capabilities.hasTransport(
                                    NetworkCapabilities.TRANSPORT_CELLULAR
                                )
                            ) {
                                connectionType = "cellular";
                            } else if (
                                capabilities.hasTransport(
                                    NetworkCapabilities.TRANSPORT_ETHERNET
                                )
                            ) {
                                connectionType = "ethernet";
                            } else if (
                                capabilities.hasTransport(
                                    NetworkCapabilities.TRANSPORT_VPN
                                )
                            ) {
                                connectionType = "vpn";
                            } else {
                                connectionType = "unknown";
                            }
                        }
                        LinkProperties properties =
                            manager.getLinkProperties(active);
                        if (properties != null) {
                            interfaceName = properties.getInterfaceName();
                        }
                    }
                }
            }
        } catch (Throwable error) {
            Log.w(
                TAG,
                "Unable to read Android network info: " + error.getMessage()
            );
        }
        result.put(
            "network_connection_type",
            connectionType == null ? JSONObject.NULL : connectionType
        );
        result.put(
            "network_interface",
            interfaceName == null ? JSONObject.NULL : interfaceName
        );
        // SSID requires location/nearby-Wi-Fi permission on modern Android.
        result.put("network_ssid", JSONObject.NULL);

        double[] rates = readNetworkRates();
        result.put(
            "network_download_bytes_s",
            rates == null ? JSONObject.NULL : rates[0]
        );
        result.put(
            "network_upload_bytes_s",
            rates == null ? JSONObject.NULL : rates[1]
        );
    }

    private static double[] readNetworkRates() {
        synchronized (NETWORK_LOCK) {
            try {
                long rx = TrafficStats.getTotalRxBytes();
                long tx = TrafficStats.getTotalTxBytes();
                long wall = SystemClock.elapsedRealtime();
                if (
                    rx == TrafficStats.UNSUPPORTED ||
                    tx == TrafficStats.UNSUPPORTED
                ) {
                    return null;
                }
                if (lastNetworkSample == null) {
                    lastNetworkSample = new long[] { rx, tx, wall };
                    if (!sleepForSample()) {
                        return null;
                    }
                    rx = TrafficStats.getTotalRxBytes();
                    tx = TrafficStats.getTotalTxBytes();
                    wall = SystemClock.elapsedRealtime();
                    if (
                        rx == TrafficStats.UNSUPPORTED ||
                        tx == TrafficStats.UNSUPPORTED
                    ) {
                        return null;
                    }
                }
                long[] previous = lastNetworkSample;
                lastNetworkSample = new long[] { rx, tx, wall };
                return computeNetworkRates(
                    previous[0],
                    previous[1],
                    previous[2],
                    rx,
                    tx,
                    wall
                );
            } catch (Throwable error) {
                Log.w(
                    TAG,
                    "Unable to read Android network traffic: " +
                    error.getMessage()
                );
                return null;
            }
        }
    }

    private static Double readMemoryUsagePercent(Context context) {
        if (context == null) {
            return null;
        }
        try {
            ActivityManager manager =
                (ActivityManager) context.getSystemService(
                    Context.ACTIVITY_SERVICE
                );
            if (manager == null) {
                return null;
            }
            ActivityManager.MemoryInfo info =
                new ActivityManager.MemoryInfo();
            manager.getMemoryInfo(info);
            if (info.totalMem <= 0L) {
                return null;
            }
            double percent =
                (100.0 * (double) (info.totalMem - info.availMem)) /
                (double) info.totalMem;
            return round1(clampPercent(percent));
        } catch (Throwable error) {
            Log.w(
                TAG,
                "Unable to read Android memory info: " + error.getMessage()
            );
            return null;
        }
    }

    private static Double readDiskUsagePercent(Context context) {
        if (context == null) {
            return null;
        }
        try {
            String path = "/data";
            if (context.getFilesDir() != null) {
                path = context.getFilesDir().getAbsolutePath();
            }
            StatFs stat = new StatFs(path);
            long total = stat.getTotalBytes();
            long available = stat.getAvailableBytes();
            if (total <= 0L) {
                return null;
            }
            double percent =
                (100.0 * (double) (total - available)) / (double) total;
            return round1(clampPercent(percent));
        } catch (Throwable error) {
            Log.w(
                TAG,
                "Unable to read Android storage stats: " + error.getMessage()
            );
            return null;
        }
    }

    private static Long readUptimeSeconds() {
        try {
            long millis = SystemClock.elapsedRealtime();
            if (millis < 0L) {
                return null;
            }
            return millis / 1000L;
        } catch (Throwable error) {
            Log.w(
                TAG,
                "Unable to read Android uptime: " + error.getMessage()
            );
            return null;
        }
    }

    private static double clampPercent(double value) {
        if (value < 0.0) {
            return 0.0;
        }
        if (value > 100.0) {
            return 100.0;
        }
        return value;
    }

    private static double round1(double value) {
        return Math.round(value * 10.0) / 10.0;
    }
}
