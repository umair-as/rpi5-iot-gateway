FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
SRC_URI += "file://70-iotgw-fan.rules"

# The gpio and pwm PROGRAM rules chgrp/chmod the legacy sysfs interfaces
# (/sys/class/gpio, each gpiochip's and each pwmchip's sysfs directory).
# - gpio: this kernel builds without CONFIG_GPIO_SYSFS. GPIO is the character
#   device only, whose group the plain SUBSYSTEM=="gpio" GROUP= rule in the
#   same file already sets.
# - pwm: the only PWM chip is the one behind the fan header, and the pwm-fan
#   driver owns it. The gpio group has no business changing the fan's PWM.
# Both cost udev_t a sysfs setattr on every add, which SELinux denies.
do_install:append() {
    rules=${D}${sysconfdir}/udev/rules.d
    sed -i -e '/^SUBSYSTEM=="gpio".*PROGRAM=/d' -e '/^SUBSYSTEM=="pwm".*PROGRAM=/d' \
        $rules/99-com.rules
    if grep -Eq '^SUBSYSTEM=="(gpio|pwm)".*PROGRAM=' $rules/99-com.rules; then
        bbfatal "99-com.rules: sysfs GPIO/PWM PROGRAM rules still present"
    fi
    grep -q '^SUBSYSTEM=="gpio", GROUP="gpio"' $rules/99-com.rules || \
        bbfatal "99-com.rules: the gpiochip GROUP rule is gone; review this bbappend"
    install -m 0644 ${UNPACKDIR}/70-iotgw-fan.rules $rules/
}
