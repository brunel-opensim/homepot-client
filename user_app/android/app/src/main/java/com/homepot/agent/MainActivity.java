package com.homepot.agent;

import android.os.Bundle;
import androidx.activity.EdgeToEdge;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(HomepotAgentPlugin.class);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        AppEventLog.info(
            this,
            "application",
            "HOMEPOT Agent " + BuildConfig.VERSION_NAME + " UI started"
        );
    }
}
