# R8 rules for the *test* APK when instrumentation targets the minified
# release variant. Nothing here ships in the production APK and no application
# classes are kept; JUnit/AndroidJUnitRunner discover tests by reflection.

-keepattributes *Annotation*,Signature,InnerClasses,EnclosingMethod
-keep @org.junit.runner.RunWith class * { *; }
-keepclasseswithmembers class * {
    @org.junit.Test <methods>;
}
-keep class * extends org.junit.runner.Runner { *; }
-keep class * extends org.junit.rules.TestRule { *; }
-keep class androidx.test.** { *; }
-keep class org.junit.** { *; }
-keep class org.hamcrest.** { *; }
-keep class com.homepot.agent.ReleaseSmokeTest { *; }
-dontwarn androidx.test.**
-dontwarn org.junit.**
-dontwarn org.hamcrest.**
