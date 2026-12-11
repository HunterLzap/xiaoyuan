package com.ryan406.xiaoyuan

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge

/**
 * 应用入口：初始化依赖容器并接入小圆主题与根界面。
 */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val container = XiaoyuanAppContainer.getInstance(applicationContext)
        setContent {
            XiaoyuanApp(container)
        }
    }
}
