package com.homepot.agent;

import android.app.job.JobParameters;
import android.app.job.JobService;

/** Retries durable APK install result delivery after process death or offline. */
public class ApkResultRetryService extends JobService {

    @Override
    public boolean onStartJob(JobParameters params) {
        Thread worker = new Thread(
            () -> {
                boolean pending;
                try {
                    pending = ApkResultOutbox.flushBlocking(
                        getApplicationContext()
                    );
                } catch (Throwable error) {
                    pending = true;
                }
                jobFinished(params, pending);
            },
            "homepot-apk-result-job"
        );
        worker.setDaemon(true);
        worker.start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        // Keep pending outcomes scheduled if Android stops the job early.
        return true;
    }
}
