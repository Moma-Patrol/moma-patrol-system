#!/usr/bin/env python3
import rospy
from std_msgs.msg import String
from std_srvs.srv import Trigger, TriggerResponse


def main():
    rospy.init_node("fake_component")
    publisher = rospy.Publisher("/fake/heartbeat", String, queue_size=1)
    rospy.Service("/fake/ready", Trigger, lambda _: TriggerResponse(True, "ready"))
    rate = rospy.Rate(5.0)
    while not rospy.is_shutdown():
        publisher.publish(String(data="alive"))
        rate.sleep()


if __name__ == "__main__":
    main()
