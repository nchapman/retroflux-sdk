use super::{VkFeatures, vk};

macro_rules! feature_adapter {
    ($($name:ident = $bit:literal => $field:ident,)+) => {
        /// Select the renderer's supported subset and merge it into the
        /// frontend's required features. Only report the subset after device
        /// creation succeeds. The frontend's own flags aren't renderer grants.
        pub fn select_features(
            requested: VkFeatures,
            available: &vk::PhysicalDeviceFeatures,
            required: &vk::PhysicalDeviceFeatures,
        ) -> (VkFeatures, vk::PhysicalDeviceFeatures) {
            let mut selected = VkFeatures::NONE;
            let features = vk::PhysicalDeviceFeatures {
                $($field: if requested.contains(VkFeatures::$name) && available.$field == vk::TRUE {
                    selected = selected.union(VkFeatures::$name);
                    vk::TRUE
                } else {
                    required.$field
                },)+
            };
            (selected, features)
        }

        #[test]
        fn every_request_enables_exactly_one_distinct_driver_flag() {
            let all = vk::PhysicalDeviceFeatures { $($field: vk::TRUE,)+ };
            let none = vk::PhysicalDeviceFeatures::default();
            let flags = [$(VkFeatures::$name,)+];
            assert_eq!(flags.len(), 55);
            for requested in flags {
                let (selected, info) = select_features(requested, &all, &none);
                assert_eq!(selected, requested);
                let enabled = [$(info.$field,)+];
                assert_eq!(enabled.iter().sum::<u32>(), 1, "{requested:?}");

                let (selected, info) = select_features(requested, &none, &all);
                assert!(selected.is_empty());
                assert_eq!([$(info.$field,)+], [vk::TRUE; 55]);
            }
        }
    };
}

retroflux_core::retroflux_vk_features!(feature_adapter);
