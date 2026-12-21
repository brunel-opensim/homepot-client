package com.homepot.agent;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

/** Host-side tests for Android /proc/stat parsing and CPU percentage math. */
public class SystemMetricsCollectorTest {

    @Test
    public void parsesAggregateCpuLineAndExcludesGuestFields() {
        long[] times = SystemMetricsCollector.parseCpuTimes(
            "cpu  100 10 20 500 40 5 5 2 999 888"
        );
        // total = user+nice+system+idle+iowait+irq+softirq+steal = 682
        // idle = idle+iowait = 540; guest fields are already in user/nice.
        assertArrayEquals(new long[] { 682L, 540L }, times);
    }

    @Test
    public void parsesMinimalFourFieldCpuLine() {
        long[] times = SystemMetricsCollector.parseCpuTimes("cpu 10 2 3 85");
        assertArrayEquals(new long[] { 100L, 85L }, times);
    }

    @Test
    public void rejectsMalformedCpuLines() {
        assertNull(SystemMetricsCollector.parseCpuTimes(null));
        assertNull(SystemMetricsCollector.parseCpuTimes(""));
        assertNull(SystemMetricsCollector.parseCpuTimes("intr 123 456"));
        assertNull(SystemMetricsCollector.parseCpuTimes("cpu 10 20"));
        assertNull(SystemMetricsCollector.parseCpuTimes("cpu 10 x 20 30"));
    }

    @Test
    public void computesCpuPercentFromDeltas() {
        long[] previous = new long[] { 1000L, 800L };
        long[] current = new long[] { 1500L, 1200L };
        Double percent = SystemMetricsCollector.computeCpuPercent(
            previous,
            current
        );
        assertEquals(20.0, percent, 0.001);
    }

    @Test
    public void clampsCpuPercentAndHandlesMissingDeltas() {
        assertEquals(
            100.0,
            SystemMetricsCollector.computeCpuPercent(
                new long[] { 100L, 50L },
                new long[] { 150L, 50L }
            ),
            0.001
        );
        assertEquals(
            0.0,
            SystemMetricsCollector.computeCpuPercent(
                new long[] { 100L, 50L },
                new long[] { 150L, 100L }
            ),
            0.001
        );
        assertNull(
            SystemMetricsCollector.computeCpuPercent(
                new long[] { 100L, 50L },
                new long[] { 100L, 50L }
            )
        );
        assertNull(SystemMetricsCollector.computeCpuPercent(null, null));
    }

    @Test
    public void computesNetworkRatesFromTrafficStatsDeltas() {
        double[] rates = SystemMetricsCollector.computeNetworkRates(
            1000L,
            500L,
            1000L,
            3000L,
            1500L,
            2000L
        );
        assertEquals(2000.0, rates[0], 0.001);
        assertEquals(1000.0, rates[1], 0.001);

        double[] clamped = SystemMetricsCollector.computeNetworkRates(
            1000L,
            500L,
            1000L,
            900L,
            400L,
            2000L
        );
        assertEquals(0.0, clamped[0], 0.001);
        assertEquals(0.0, clamped[1], 0.001);
        assertNull(
            SystemMetricsCollector.computeNetworkRates(
                0L,
                0L,
                1000L,
                10L,
                10L,
                1000L
            )
        );
    }

    @Test
    public void computesProcessCpuPercentFromCpuAndWallDeltas() {
        assertEquals(
            25.0,
            SystemMetricsCollector.computeProcessCpuPercent(
                100L,
                150L,
                1000L,
                1200L
            ),
            0.001
        );
        assertEquals(
            100.0,
            SystemMetricsCollector.computeProcessCpuPercent(
                0L,
                500L,
                1000L,
                1100L
            ),
            0.001
        );
        assertNull(
            SystemMetricsCollector.computeProcessCpuPercent(
                100L,
                150L,
                1000L,
                1000L
            )
        );
    }
}
