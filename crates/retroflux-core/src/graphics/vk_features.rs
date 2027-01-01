//! Vulkan's base feature block, independent of the host's Vulkan bindings.

/// Optional device features from `VkPhysicalDeviceFeatures`. Combine requests
/// with [`Self::union`] and check [`Self::contains`] on the enabled set.
/// This does not request extensions, extra queues or newer feature chains.
#[derive(Clone, Copy, Default, PartialEq, Eq)]
pub struct VkFeatures(u64);

impl VkFeatures {
    pub const NONE: Self = Self(0);

    pub const fn is_empty(self) -> bool {
        self.0 == 0
    }

    pub const fn contains(self, features: Self) -> bool {
        self.intersection(features).0 == features.0
    }

    pub const fn union(self, other: Self) -> Self {
        Self(self.0 | other.0)
    }

    pub const fn intersection(self, other: Self) -> Self {
        Self(self.0 & other.0)
    }
}

// Keep the public names and the ash adapter in retroflux-graphics in sync
// without depending on Vulkan here or assuming a driver struct layout.
#[doc(hidden)]
#[macro_export]
macro_rules! retroflux_vk_features {
    ($apply:ident) => {
        $apply! {
            ROBUST_BUFFER_ACCESS = 0 => robust_buffer_access,
            FULL_DRAW_INDEX_UINT32 = 1 => full_draw_index_uint32,
            IMAGE_CUBE_ARRAY = 2 => image_cube_array,
            INDEPENDENT_BLEND = 3 => independent_blend,
            GEOMETRY_SHADER = 4 => geometry_shader,
            TESSELLATION_SHADER = 5 => tessellation_shader,
            SAMPLE_RATE_SHADING = 6 => sample_rate_shading,
            DUAL_SRC_BLEND = 7 => dual_src_blend,
            LOGIC_OP = 8 => logic_op,
            MULTI_DRAW_INDIRECT = 9 => multi_draw_indirect,
            DRAW_INDIRECT_FIRST_INSTANCE = 10 => draw_indirect_first_instance,
            DEPTH_CLAMP = 11 => depth_clamp,
            DEPTH_BIAS_CLAMP = 12 => depth_bias_clamp,
            FILL_MODE_NON_SOLID = 13 => fill_mode_non_solid,
            DEPTH_BOUNDS = 14 => depth_bounds,
            WIDE_LINES = 15 => wide_lines,
            LARGE_POINTS = 16 => large_points,
            ALPHA_TO_ONE = 17 => alpha_to_one,
            MULTI_VIEWPORT = 18 => multi_viewport,
            SAMPLER_ANISOTROPY = 19 => sampler_anisotropy,
            TEXTURE_COMPRESSION_ETC2 = 20 => texture_compression_etc2,
            TEXTURE_COMPRESSION_ASTC_LDR = 21 => texture_compression_astc_ldr,
            TEXTURE_COMPRESSION_BC = 22 => texture_compression_bc,
            OCCLUSION_QUERY_PRECISE = 23 => occlusion_query_precise,
            PIPELINE_STATISTICS_QUERY = 24 => pipeline_statistics_query,
            VERTEX_PIPELINE_STORES_AND_ATOMICS = 25 => vertex_pipeline_stores_and_atomics,
            FRAGMENT_STORES_AND_ATOMICS = 26 => fragment_stores_and_atomics,
            SHADER_TESSELLATION_AND_GEOMETRY_POINT_SIZE = 27 => shader_tessellation_and_geometry_point_size,
            SHADER_IMAGE_GATHER_EXTENDED = 28 => shader_image_gather_extended,
            SHADER_STORAGE_IMAGE_EXTENDED_FORMATS = 29 => shader_storage_image_extended_formats,
            SHADER_STORAGE_IMAGE_MULTISAMPLE = 30 => shader_storage_image_multisample,
            SHADER_STORAGE_IMAGE_READ_WITHOUT_FORMAT = 31 => shader_storage_image_read_without_format,
            SHADER_STORAGE_IMAGE_WRITE_WITHOUT_FORMAT = 32 => shader_storage_image_write_without_format,
            SHADER_UNIFORM_BUFFER_ARRAY_DYNAMIC_INDEXING = 33 => shader_uniform_buffer_array_dynamic_indexing,
            SHADER_SAMPLED_IMAGE_ARRAY_DYNAMIC_INDEXING = 34 => shader_sampled_image_array_dynamic_indexing,
            SHADER_STORAGE_BUFFER_ARRAY_DYNAMIC_INDEXING = 35 => shader_storage_buffer_array_dynamic_indexing,
            SHADER_STORAGE_IMAGE_ARRAY_DYNAMIC_INDEXING = 36 => shader_storage_image_array_dynamic_indexing,
            SHADER_CLIP_DISTANCE = 37 => shader_clip_distance,
            SHADER_CULL_DISTANCE = 38 => shader_cull_distance,
            SHADER_FLOAT64 = 39 => shader_float64,
            SHADER_INT64 = 40 => shader_int64,
            SHADER_INT16 = 41 => shader_int16,
            SHADER_RESOURCE_RESIDENCY = 42 => shader_resource_residency,
            SHADER_RESOURCE_MIN_LOD = 43 => shader_resource_min_lod,
            SPARSE_BINDING = 44 => sparse_binding,
            SPARSE_RESIDENCY_BUFFER = 45 => sparse_residency_buffer,
            SPARSE_RESIDENCY_IMAGE_2D = 46 => sparse_residency_image2_d,
            SPARSE_RESIDENCY_IMAGE_3D = 47 => sparse_residency_image3_d,
            SPARSE_RESIDENCY_2_SAMPLES = 48 => sparse_residency2_samples,
            SPARSE_RESIDENCY_4_SAMPLES = 49 => sparse_residency4_samples,
            SPARSE_RESIDENCY_8_SAMPLES = 50 => sparse_residency8_samples,
            SPARSE_RESIDENCY_16_SAMPLES = 51 => sparse_residency16_samples,
            SPARSE_RESIDENCY_ALIASED = 52 => sparse_residency_aliased,
            VARIABLE_MULTISAMPLE_RATE = 53 => variable_multisample_rate,
            INHERITED_QUERIES = 54 => inherited_queries,
        }
    };
}

macro_rules! define_features {
    ($($name:ident = $bit:literal => $field:ident,)+) => {
        impl VkFeatures {
            $(pub const $name: Self = Self(1 << $bit);)+
        }

        impl std::fmt::Debug for VkFeatures {
            fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                let mut set = f.debug_set();
                $(if self.contains(Self::$name) {
                    set.entry(&stringify!($field));
                })+
                set.finish()
            }
        }
    };
}

retroflux_vk_features!(define_features);
