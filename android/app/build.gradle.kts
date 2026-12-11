plugins { id("com.android.application") }

android {
    namespace = "eg.aphone.phone"
    compileSdk = 34
    defaultConfig {
        applicationId = "eg.aphone.phone"
        minSdk = 24
        targetSdk = 34
        versionCode = 1
        versionName = "0.1"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
