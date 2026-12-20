# Release instrumentation runs the AndroidJUnitRunner against the minified
# release APK. The test APK links shared runtime dependencies from the app
# APK, but production R8 can remove library classes the app never touches
# (for example Kotlin stdlib facades and androidx.tracing used by the runner),
# crashing instrumentation before test discovery. Keep only those harness
# dependency namespaces for release test builds; never keep application
# classes or reflective entry points.
-keep class kotlin.** { *; }
-keep class androidx.tracing.** { *; }
-dontwarn kotlin.**
-dontwarn androidx.tracing.**
