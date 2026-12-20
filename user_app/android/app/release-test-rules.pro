# Release-variant instrumentation tests compile against unminified source class
# names and access package-private helpers. Keep app classes only for the
# release-test build; normal release builds do not apply this file.
-keep class com.homepot.agent.** { *; }
