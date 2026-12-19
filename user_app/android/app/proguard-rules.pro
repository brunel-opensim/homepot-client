# Add project specific ProGuard rules here.
# You can control the set of applied configuration files using the
# proguardFiles setting in build.gradle.
#
# For more details, see
#   http://developer.android.com/guide/developing/tools/proguard.html

# If your project uses WebView with JS, uncomment the following
# and specify the fully qualified class name to the JavaScript interface
# class:
#-keepclassmembers class fqcn.of.javascript.interface.for.webview {
#   public *;
#}

# Keep the native bridge methods Chaquopy invokes reflectively from Python.
# These names are part of the Java <-> Python seam and must survive minification.
-keepclassmembers class com.homepot.agent.AgentConfigStore {
    public java.lang.String readAllJson();
    public void writeAllJson(java.lang.String);
    public void clear();
}
-keepclassmembers class com.homepot.agent.PythonBridgeCallback {
    public void onEvent(java.lang.String);
    public void on_event(java.lang.String);
    public java.lang.String executeAction(java.lang.String, java.lang.String);
    public java.lang.String execute_action(java.lang.String, java.lang.String);
}
-keepclassmembers class com.homepot.agent.HomepotAgentPlugin {
    @com.getcapacitor.PluginMethod <methods>;
    @com.getcapacitor.annotation.PermissionCallback <methods>;
}

# Uncomment this to preserve the line number information for
# debugging stack traces.
#-keepattributes SourceFile,LineNumberTable

# If you keep the line number information, uncomment this to
# hide the original source file name.
#-renamesourcefileattribute SourceFile
